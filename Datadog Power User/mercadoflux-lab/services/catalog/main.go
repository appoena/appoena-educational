package main

import (
	"context"
	"crypto/subtle"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	stdlog "log"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	_ "github.com/lib/pq"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"
	"github.com/redis/go-redis/v9"
	log "github.com/sirupsen/logrus"
)

var db *sql.DB
var cache *redis.Client
var badCache *redis.Client
var token = os.Getenv("LAB_TOKEN")
var mu sync.RWMutex
var flags = map[string]bool{
	"catalog_latency": false, "cache_bypass": false, "redis_failure": false,
	"inventory_lock": false, "inventory_error": false,
}
var httpRequests = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "mercadoflux_catalog_http_requests_total", Help: "Requisicoes HTTP"}, []string{"route", "status"})
var sqlDuration = prometheus.NewHistogramVec(prometheus.HistogramOpts{Name: "mercadoflux_catalog_db_seconds", Help: "Latencia SQL", Buckets: prometheus.DefBuckets}, []string{"query"})
var cacheCounter = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "mercadoflux_catalog_cache_total", Help: "Cache hit/miss/error"}, []string{"result"})

func env(name, def string) string {
	if v := os.Getenv(name); v != "" {
		return v
	}
	return def
}
func fault(name string) bool { mu.RLock(); defer mu.RUnlock(); return flags[name] }
func reply(w http.ResponseWriter, status int, payload interface{}) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}
func errReply(w http.ResponseWriter, status int, msg string) {
	reply(w, status, map[string]string{"error": msg})
}
func logEvent(ctx context.Context, level, event string, fields map[string]interface{}) {
	parsed, err := log.ParseLevel(level)
	if err != nil {
		parsed = log.InfoLevel
	}
	log.WithContext(ctx).WithFields(log.Fields(fields)).WithField("event", event).Log(parsed, event)
}

// Executa a operação SQL e registra sua duração. Nesta versão nenhum span é criado.
func measureSQL(ctx context.Context, name string, work func(context.Context) error) error {
	started := time.Now()
	err := work(ctx)
	sqlDuration.WithLabelValues(name).Observe(time.Since(started).Seconds())
	return err
}
func listProducts(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	bypass := fault("cache_bypass")
	if fault("redis_failure") {
		_, err := badCache.Get(ctx, "products").Result()
		if err != nil {
			logEvent(ctx, "error", "redis_connection_refused", map[string]interface{}{"error": err.Error()})
			errReply(w, 503, "Redis indisponivel (cenario)")
			return
		}
	}
	if !bypass {
		if v, err := cache.Get(ctx, "products").Result(); err == nil {
			cacheCounter.WithLabelValues("hit").Inc()
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(v))
			return
		}
		cacheCounter.WithLabelValues("miss").Inc()
	}
	var products []map[string]interface{}
	err := measureSQL(ctx, "postgres.products.select", func(c context.Context) error {
		if fault("catalog_latency") {
			if _, e := db.ExecContext(c, "SELECT pg_sleep(2)"); e != nil {
				return e
			}
		}
		rows, e := db.QueryContext(c, "SELECT sku,name,price_cents,stock,category,description,rating,review_count,badge FROM products ORDER BY sku")
		if e != nil {
			return e
		}
		defer rows.Close()
		products = make([]map[string]interface{}, 0)
		for rows.Next() {
			var sku, name, category, description, badge string
			var price, stock, reviewCount int
			var rating float64
			if e = rows.Scan(&sku, &name, &price, &stock, &category, &description, &rating, &reviewCount, &badge); e != nil {
				return e
			}
			products = append(products, map[string]interface{}{"sku": sku, "name": name, "price_cents": price, "stock": stock, "category": category, "description": description, "rating": rating, "review_count": reviewCount, "badge": badge})
		}
		return rows.Err()
	})
	if err != nil {
		logEvent(ctx, "error", "catalog_db_failed", map[string]interface{}{"error": err.Error()})
		errReply(w, 503, "Database failure")
		return
	}
	b, _ := json.Marshal(products)
	if !bypass {
		_ = cache.Set(ctx, "products", b, 15*time.Second).Err()
	}
	reply(w, 200, products)
}

type reserveReq struct {
	SKU      string `json:"sku"`
	Quantity int    `json:"quantity"`
}

func inventory(w http.ResponseWriter, r *http.Request, release bool) {
	ctx := r.Context()
	var body reserveReq
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil || body.Quantity < 1 || body.Quantity > 5 || len(body.SKU) > 30 {
		errReply(w, 400, "sku/quantity invalidos")
		return
	}
	if fault("inventory_error") && !release {
		logEvent(ctx, "error", "inventory_unavailable", nil)
		errReply(w, 503, "Inventory unavailable")
		return
	}
	status := 200
	var price, stock int
	err := measureSQL(ctx, "postgres.inventory.update", func(c context.Context) error {
		tx, e := db.BeginTx(c, nil)
		if e != nil {
			return e
		}
		defer tx.Rollback()
		if fault("inventory_lock") && !release {
			if e = tx.QueryRowContext(c, "SELECT price_cents FROM products WHERE sku=$1 FOR UPDATE", body.SKU).Scan(&price); e != nil {
				return e
			}
			if _, e = tx.ExecContext(c, "SELECT pg_sleep(2)"); e != nil {
				return e
			}
		}
		if release {
			e = tx.QueryRowContext(c, "UPDATE products SET stock=stock+$2 WHERE sku=$1 RETURNING price_cents,stock", body.SKU, body.Quantity).Scan(&price, &stock)
		} else {
			e = tx.QueryRowContext(c, "UPDATE products SET stock=stock-$2 WHERE sku=$1 AND stock >= $2 RETURNING price_cents,stock", body.SKU, body.Quantity).Scan(&price, &stock)
		}
		if e != nil {
			return e
		}
		return tx.Commit()
	})
	if err != nil {
		if errors.Is(err, sql.ErrNoRows) {
			status = 409
			logEvent(ctx, "warn", "insufficient_stock_or_unknown_sku", map[string]interface{}{"sku": body.SKU})
		} else {
			status = 503
			logEvent(ctx, "error", "inventory_sql_failure", map[string]interface{}{"error": err.Error()})
		}
		errReply(w, status, "Estoque insuficiente, SKU desconhecido ou falha na atualizacao")
		return
	}
	_ = cache.Del(ctx, "products").Err()
	logEvent(ctx, "info", "stock_changed", map[string]interface{}{"sku": body.SKU, "quantity": body.Quantity, "release": release, "stock": stock})
	reply(w, 200, map[string]interface{}{"sku": body.SKU, "price_cents": price, "quantity": body.Quantity, "stock_remaining": stock, "amount_cents": price * body.Quantity})
}
func faultsHandler(w http.ResponseWriter, r *http.Request) {
	if subtle.ConstantTimeCompare([]byte(r.Header.Get("X-Lab-Token")), []byte(token)) != 1 {
		errReply(w, 403, "Access denied")
		return
	}
	var v struct {
		Name    string `json:"name"`
		Enabled bool   `json:"enabled"`
	}
	if err := json.NewDecoder(r.Body).Decode(&v); err != nil {
		errReply(w, 400, "Invalid JSON")
		return
	}
	mu.Lock()
	_, known := flags[v.Name]
	if known {
		flags[v.Name] = v.Enabled
	}
	mu.Unlock()
	if !known {
		errReply(w, 404, "Unknown scenario")
		return
	}
	logEvent(r.Context(), "warn", "fault_toggled", map[string]interface{}{"fault": v.Name, "enabled": v.Enabled})
	reply(w, 200, map[string]interface{}{"scenario": v.Name, "enabled": v.Enabled})
}

type statusWriter struct {
	http.ResponseWriter
	status int
}

func (s *statusWriter) WriteHeader(code int) { s.status = code; s.ResponseWriter.WriteHeader(code) }
func main() {
	log.SetOutput(os.Stdout)
	log.SetFormatter(&log.JSONFormatter{TimestampFormat: time.RFC3339Nano, FieldMap: log.FieldMap{log.FieldKeyTime: "timestamp", log.FieldKeyMsg: "message"}})
	dsn := fmt.Sprintf("host=%s port=%s user=%s password=%s dbname=catalogdb sslmode=disable connect_timeout=3", env("PG_HOST", "postgres"), env("PG_PORT", "5432"), env("PG_USER", "lab"), env("PG_PASSWORD", "labpass"))
	var err error
	db, err = sql.Open("postgres", dsn)
	if err != nil {
		log.WithError(err).Fatal("catalog_db_init_failed")
	}
	defer db.Close()
	db.SetMaxOpenConns(4)
	db.SetMaxIdleConns(4)
	opts, parseErr := redis.ParseURL(env("REDIS_URL", "redis://redis:6379/0"))
	if parseErr != nil {
		log.WithError(parseErr).Fatal("catalog_cache_config_failed")
	}
	cache = redis.NewClient(opts)
	badCache = redis.NewClient(&redis.Options{Addr: "127.0.0.1:1", DialTimeout: 250 * time.Millisecond, ReadTimeout: 250 * time.Millisecond, MaxRetries: 0})
	prometheus.MustRegister(httpRequests, sqlDuration, cacheCounter)
	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, r *http.Request) {
		c, cancel := context.WithTimeout(r.Context(), time.Second)
		defer cancel()
		if db.PingContext(c) != nil {
			errReply(w, 503, "postgres unavailable")
			return
		}
		reply(w, 200, map[string]string{"status": "ok"})
	})
	mux.HandleFunc("GET /products", listProducts)
	mux.HandleFunc("POST /inventory/reserve", func(w http.ResponseWriter, r *http.Request) { inventory(w, r, false) })
	mux.HandleFunc("POST /inventory/release", func(w http.ResponseWriter, r *http.Request) { inventory(w, r, true) })
	mux.HandleFunc("POST /__lab/faults", faultsHandler)
	mux.Handle("GET /metrics", promhttp.Handler())
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		sw := &statusWriter{ResponseWriter: w, status: 200}
		mux.ServeHTTP(sw, r)
		if r.URL.Path != "/metrics" {
			route := r.URL.Path
			if strings.HasPrefix(route, "/products/") {
				route = "/products/{id}"
			}
			httpRequests.WithLabelValues(route, strconv.Itoa(sw.status)).Inc()
		}
	})
	logEvent(context.Background(), "info", "catalog_started", nil)
	server := &http.Server{Addr: ":8001", Handler: handler, ErrorLog: stdlog.New(log.StandardLogger().WriterLevel(log.ErrorLevel), "", 0)}
	if err := server.ListenAndServe(); err != nil {
		log.WithError(err).Fatal("catalog_server_failed")
	}
}
