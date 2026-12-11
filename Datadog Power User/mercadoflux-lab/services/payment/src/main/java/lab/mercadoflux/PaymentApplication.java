package lab.mercadoflux;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.event.Level;
import io.micrometer.prometheusmetrics.PrometheusMeterRegistry;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;

import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

@SpringBootApplication
@RestController
public class PaymentApplication {
    private final JdbcTemplate jdbc;
    private final PrometheusMeterRegistry prometheus;
    private static final Logger LOGGER = LoggerFactory.getLogger(PaymentApplication.class);
    private final Map<String, Boolean> faults = new ConcurrentHashMap<>();

    public PaymentApplication(JdbcTemplate jdbc, PrometheusMeterRegistry prometheus) {
        this.jdbc = jdbc;
        this.prometheus = prometheus;
        for (var fault : new String[]{"payment_latency", "payment_error", "payment_decline"}) faults.put(fault, false);
    }
    public static void main(String[] args) { SpringApplication.run(PaymentApplication.class, args); }

    private boolean active(String name) { return faults.getOrDefault(name, false); }
    private void log(String level, String event, Map<String, ?> attrs) {
        var entry = LOGGER.atLevel(Level.valueOf(level.toUpperCase(java.util.Locale.ROOT)));
        entry.addKeyValue("event", event);
        if (attrs != null) attrs.forEach((key, value) -> entry.addKeyValue(key, value));
        entry.log(event);
    }
    public record ChargeRequest(String order_id, Integer amount_cents) {}
    public record FaultRequest(String name, Boolean enabled) {}

    @GetMapping("/health") public Map<String, String> health() { return Map.of("status", "ok", "service", "mercadoflux-payment"); }
    @GetMapping(value="/metrics", produces=MediaType.TEXT_PLAIN_VALUE)
    public String metrics() { return prometheus.scrape(); }

    @PostMapping("/__lab/faults")
    public ResponseEntity<?> setFault(@RequestHeader(value="X-Lab-Token", defaultValue="") String token, @RequestBody FaultRequest request) {
        var expected = System.getenv().getOrDefault("LAB_TOKEN", "local-lab-token");
        if (!expected.equals(token)) return ResponseEntity.status(403).body(Map.of("error", "Access denied"));
        if (request == null || request.name() == null || request.enabled() == null || !faults.containsKey(request.name()))
            return ResponseEntity.status(404).body(Map.of("error", "Unknown scenario"));
        faults.put(request.name(), request.enabled());
        log("warn", "fault_toggled", Map.of("fault", request.name(), "enabled", request.enabled()));
        return ResponseEntity.ok(Map.of("scenario", request.name(), "enabled", request.enabled()));
    }

    @PostMapping("/charge")
    public ResponseEntity<?> charge(@RequestBody ChargeRequest req) {
        if (req == null || req.order_id() == null || !req.order_id().matches("[a-f0-9-]{36}") ||
            req.amount_cents() == null || req.amount_cents() <= 0)
            return ResponseEntity.badRequest().body(Map.of("error", "Invalid payment request"));
        try {
            log("info", "payment_started", Map.of("order_id", req.order_id()));
            if (active("payment_latency")) {
                try { Thread.sleep(3500); }
                catch (InterruptedException e) { Thread.currentThread().interrupt(); return ResponseEntity.status(503).body(Map.of("error", "Interrupted")); }
            }
            if (active("payment_error")) {
                log("error", "bank_gateway_503", Map.of("order_id", req.order_id()));
                return ResponseEntity.status(503).body(Map.of("error", "Simulated acquiring bank outage"));
            }
            if (active("payment_decline")) {
                log("warn", "payment_declined", Map.of("order_id", req.order_id()));
                return ResponseEntity.status(402).body(Map.of("error", "Payment declined"));
            }
            var prior = jdbc.query("SELECT id,status FROM charges WHERE order_id=?", (rs,i) ->
                Map.of("charge_id",rs.getString("id"),"status",rs.getString("status")), req.order_id());
            if (!prior.isEmpty()) return ResponseEntity.ok(prior.get(0));
            var id = UUID.randomUUID().toString();
            jdbc.update("INSERT INTO charges(id,order_id,amount_cents,status) VALUES(?,?,?,'approved')",
                id, req.order_id(), req.amount_cents());
            log("info", "payment_approved", Map.of("order_id", req.order_id(), "charge_id", id));
            return ResponseEntity.ok(Map.of("charge_id", id, "status", "approved"));
        } catch (Exception e) {
            log("error", "payment_database_error", Map.of("exception", e.getClass().getSimpleName()));
            return ResponseEntity.status(503).body(Map.of("error", "Processor storage unavailable"));
        }
    }
}
