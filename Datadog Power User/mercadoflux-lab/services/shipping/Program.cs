using System.Diagnostics;
using Microsoft.Extensions.Logging;
using System.Text.Json.Serialization;
using Npgsql;

// Deliberately NO APM/OTel SDK: students add the native Datadog .NET tracer in class.
var builder = WebApplication.CreateBuilder(args);
builder.WebHost.UseUrls("http://0.0.0.0:8006");

// Console logging: JSON by default, or plain text with SHIPPING_LOG_FORMAT=simple.
// The JSON formatter preserves structured state and scope properties.
var logFormat = (Environment.GetEnvironmentVariable("SHIPPING_LOG_FORMAT") ?? "json").Trim().ToLowerInvariant();
builder.Logging.ClearProviders();
switch (logFormat)
{
    case "json":
        builder.Logging.AddConsole(options => options.FormatterName = "mercadoflux-json");
        builder.Logging.AddConsoleFormatter<StructuredConsoleFormatter, Microsoft.Extensions.Logging.Console.ConsoleFormatterOptions>(options => options.IncludeScopes = true);
        break;
    case "simple":
        builder.Logging.AddSimpleConsole(options =>
        {
            options.IncludeScopes = true;
            options.UseUtcTimestamp = true;
            options.TimestampFormat = "yyyy-MM-ddTHH:mm:ss.fffZ ";
            options.SingleLine = true;
            options.ColorBehavior = Microsoft.Extensions.Logging.Console.LoggerColorBehavior.Disabled;
        });
        break;
    default:
        throw new InvalidOperationException("SHIPPING_LOG_FORMAT must be 'json' or 'simple'.");
}

var app = builder.Build();
var logger = app.Logger;
var token = Environment.GetEnvironmentVariable("LAB_TOKEN") ?? "local-lab-token";
var host = Environment.GetEnvironmentVariable("PG_HOST") ?? "postgres";
var user = Environment.GetEnvironmentVariable("PG_USER") ?? "lab";
var password = Environment.GetEnvironmentVariable("PG_PASSWORD") ?? "labpass";
var cs = $"Host={host};Port=5432;Username={user};Password={password};Database=shippingdb;Timeout=3;Command Timeout=6;Maximum Pool Size=8";
var faults = new Dictionary<string,bool> {
    ["shipping_latency"] = false,
    ["shipping_error"] = false,
    ["shipping_db_slow"] = false,
    ["shipping_rate_limit"] = false,
    ["shipping_label_error"] = false
};
var gate = new object();
long quotes = 0, quoteFailures = 0, shipments = 0;

bool Fault(string key) { lock(gate) return faults[key]; }

app.MapGet("/health", async () => {
    try {
        await using var conn = new NpgsqlConnection(cs);
        await conn.OpenAsync();
        await using var cmd = new NpgsqlCommand("SELECT 1", conn);
        await cmd.ExecuteScalarAsync();
        return Results.Ok(new {status="ok", service="mercadoflux-shipping"});
    } catch { return Results.Json(new {status="degraded"},statusCode:503); }
});

// Exposition is hand-written Prometheus format, NOT APM instrumentation.
app.MapGet("/metrics", () => Results.Text(
    "# HELP mercadoflux_shipping_quotes_total Fretes calculados\n# TYPE mercadoflux_shipping_quotes_total counter\n" +
    $"mercadoflux_shipping_quotes_total {Interlocked.Read(ref quotes)}\n" +
    "# HELP mercadoflux_shipping_errors_total Falhas no servico\n# TYPE mercadoflux_shipping_errors_total counter\n" +
    $"mercadoflux_shipping_errors_total {Interlocked.Read(ref quoteFailures)}\n" +
    "# HELP mercadoflux_shipping_labels_total Etiquetas geradas\n# TYPE mercadoflux_shipping_labels_total counter\n" +
    $"mercadoflux_shipping_labels_total {Interlocked.Read(ref shipments)}\n", "text/plain; version=0.0.4"));

app.MapPost("/__lab/faults", (HttpRequest http, FaultRequest req) => {
    if (http.Headers["X-Lab-Token"] != token) return Results.StatusCode(403);
    if (req.name is null || req.enabled is null) return Results.BadRequest();
    lock(gate) {
        if (!faults.ContainsKey(req.name)) return Results.NotFound();
        faults[req.name] = req.enabled.Value;
    }
    logger.LogWarning("{event} fault={fault} enabled={enabled}", "fault_toggled", req.name, req.enabled.Value);
    return Results.Ok(new {scenario=req.name, enabled=req.enabled.Value});
});

app.MapPost("/quotes", async (QuoteRequest req) => {
    Interlocked.Increment(ref quotes);
    if (req.sku is null || !System.Text.RegularExpressions.Regex.IsMatch(req.sku,"^[A-Z0-9-]{3,30}$") ||
        req.quantity is <1 or >30 || req.amount_cents <= 0 || req.postal_code is null ||
        !System.Text.RegularExpressions.Regex.IsMatch(req.postal_code,"^[0-9]{8}$") ||
        req.shipping_method is not ("standard" or "express"))
        return Results.BadRequest(new {error="Dados de entrega invalidos"});
    var started = Stopwatch.StartNew();
    try {
        if (Fault("shipping_error")) {
            Interlocked.Increment(ref quoteFailures);
            logger.LogError("{event} sku={sku}", "carrier_gateway_unavailable", req.sku);
            return Results.Json(new {error="Transportadora indisponivel"},statusCode:503);
        }
        if (Fault("shipping_rate_limit")) {
            Interlocked.Increment(ref quoteFailures);
            logger.LogWarning("{event}", "carrier_rate_limited");
            return Results.Json(new {error="Limite de requisicoes excedido"},statusCode:429);
        }
        if (Fault("shipping_latency")) await Task.Delay(2700);
        await using var conn = new NpgsqlConnection(cs);
        await conn.OpenAsync();
        if (Fault("shipping_db_slow")) {
            await using var slow = new NpgsqlCommand("SELECT pg_sleep(2.1)",conn);
            await slow.ExecuteNonQueryAsync();
        }
        var region = int.Parse(req.postal_code[..1]);
        var subtotal = req.amount_cents;
        var baseFreight = region switch { <= 3 => 1590, <= 6 => 2190, _ => 2990 };
        var surcharge = req.quantity > 1 ? (req.quantity-1) * 390 : 0;
        var shipping = req.shipping_method == "express" ? baseFreight * 2 + surcharge :
            subtotal >= 49900 ? 0 : baseFreight + surcharge;
        var days = req.shipping_method == "express" ? 2 + region/4 : 5 + region/3;
        await using var cmd = new NpgsqlCommand(
            "INSERT INTO shipping_quotes(sku,quantity,postal_code,shipping_method,shipping_cents) VALUES(@sku,@qty,@postal,@method,@shipping)",conn);
        cmd.Parameters.AddWithValue("sku",req.sku);
        cmd.Parameters.AddWithValue("qty",req.quantity);
        cmd.Parameters.AddWithValue("postal",req.postal_code);
        cmd.Parameters.AddWithValue("method",req.shipping_method);
        cmd.Parameters.AddWithValue("shipping",shipping);
        await cmd.ExecuteNonQueryAsync();
        logger.LogInformation("{event} sku={sku} method={method} shipping_cents={shipping_cents} duration_ms={duration_ms}",
            "shipping_quote_calculated", req.sku, req.shipping_method, shipping, started.ElapsedMilliseconds);
        return Results.Ok(new { shipping_cents=shipping, shipping_method=req.shipping_method,
            estimated_days=days, provider="MercadoFlux Entregas", currency="BRL" });
    } catch(Exception e) {
        Interlocked.Increment(ref quoteFailures);
        logger.LogError("{event} exception={exception} duration_ms={duration_ms}",
            "shipping_quote_failed", e.GetType().Name, started.ElapsedMilliseconds);
        return Results.Json(new {error="Nao foi possivel cotar a entrega"},statusCode:503);
    }
});

app.MapPost("/shipments", async (ShipmentRequest req) => {
    if (req.order_id is null || !Guid.TryParse(req.order_id,out _) || req.sku is null ||
        req.postal_code is null || !System.Text.RegularExpressions.Regex.IsMatch(req.postal_code,"^[0-9]{8}$") ||
        req.shipping_method is not ("standard" or "express")) return Results.BadRequest();
    if (Fault("shipping_label_error")) {
        logger.LogError("{event} order_id={order_id}", "carrier_label_failure", req.order_id);
        return Results.Json(new {error="Emissao de etiqueta indisponivel"},statusCode:503);
    }
    try {
        await using var conn = new NpgsqlConnection(cs);
        await conn.OpenAsync();
        var tracking = "MFX" + req.order_id.Replace("-", "")[..12].ToUpperInvariant();
        await using var cmd = new NpgsqlCommand(@"
           INSERT INTO shipments(id,order_id,sku,postal_code,shipping_method,tracking_code)
           VALUES(@id,@order,@sku,@postal,@method,@tracking)
           ON CONFLICT(order_id) DO UPDATE SET order_id=EXCLUDED.order_id
           RETURNING tracking_code,status",conn);
        cmd.Parameters.AddWithValue("id",Guid.NewGuid().ToString());
        cmd.Parameters.AddWithValue("order",req.order_id);
        cmd.Parameters.AddWithValue("sku",req.sku);
        cmd.Parameters.AddWithValue("postal",req.postal_code);
        cmd.Parameters.AddWithValue("method",req.shipping_method);
        cmd.Parameters.AddWithValue("tracking",tracking);
        await using var reader = await cmd.ExecuteReaderAsync();
        await reader.ReadAsync();
        var storedTracking = reader.GetString(0);
        var status = reader.GetString(1);
        Interlocked.Increment(ref shipments);
        logger.LogInformation("{event} order_id={order_id} tracking_code={tracking_code}",
            "shipment_label_created", req.order_id, storedTracking);
        return Results.Ok(new { order_id=req.order_id, tracking_code=storedTracking, status });
    } catch(Exception e) {
        logger.LogError("{event} order_id={order_id} exception={exception}",
            "shipment_create_failed", req.order_id, e.GetType().Name);
        return Results.Json(new {error="Falha na expedicao"},statusCode:503);
    }
});

app.MapGet("/shipments/{orderId}", async(string orderId) => {
    if (!Guid.TryParse(orderId,out _)) return Results.BadRequest();
    try {
        await using var conn = new NpgsqlConnection(cs);
        await conn.OpenAsync();
        await using var cmd = new NpgsqlCommand(
            "SELECT tracking_code,status,shipping_method,created_at FROM shipments WHERE order_id=@id",conn);
        cmd.Parameters.AddWithValue("id",orderId);
        await using var reader = await cmd.ExecuteReaderAsync();
        if (!await reader.ReadAsync()) return Results.NotFound();
        return Results.Ok(new {order_id=orderId,tracking_code=reader.GetString(0),status=reader.GetString(1),
            shipping_method=reader.GetString(2),created_at=reader.GetDateTime(3)});
    } catch(Exception e) {
        logger.LogError("{event} exception={exception}", "shipment_lookup_failed", e.GetType().Name);
        return Results.StatusCode(503);
    }
});

logger.LogInformation("{event} port={port}", "shipping_started", 8006);
app.Run();

record QuoteRequest(
    [property:JsonPropertyName("sku")] string? sku,
    [property:JsonPropertyName("quantity")] int quantity,
    [property:JsonPropertyName("amount_cents")] int amount_cents,
    [property:JsonPropertyName("postal_code")] string? postal_code,
    [property:JsonPropertyName("shipping_method")] string? shipping_method);
record ShipmentRequest(
    [property:JsonPropertyName("order_id")] string? order_id,
    [property:JsonPropertyName("sku")] string? sku,
    [property:JsonPropertyName("postal_code")] string? postal_code,
    [property:JsonPropertyName("shipping_method")] string? shipping_method);
record FaultRequest(string? name,bool? enabled);
