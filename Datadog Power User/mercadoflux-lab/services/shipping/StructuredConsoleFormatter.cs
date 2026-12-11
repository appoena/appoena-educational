using System.Text.Json;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;
using Microsoft.Extensions.Logging.Console;

// Generic JSON console formatter: includes all structured state and scopes.
public sealed class StructuredConsoleFormatter : ConsoleFormatter
{
    public StructuredConsoleFormatter() : base("mercadoflux-json") { }

    private static void AddProperties(object? state, Dictionary<string, object?> target)
    {
        if (state is not IEnumerable<KeyValuePair<string, object?>> properties) return;
        foreach (var property in properties)
        {
            if (property.Key == "{OriginalFormat}") continue;
            var value = property.Value;
            target[property.Key] = value is null or string or bool or byte or sbyte or short or ushort
                or int or uint or long or ulong or float or double or decimal
                ? value : value.ToString();
        }
    }

    public override void Write<TState>(in LogEntry<TState> logEntry,
        IExternalScopeProvider? scopeProvider, TextWriter textWriter)
    {
        var fields = new Dictionary<string, object?>();
        scopeProvider?.ForEachScope((scope, target) => AddProperties(scope, target), fields);
        AddProperties(logEntry.State, fields);
        fields["timestamp"] = DateTimeOffset.UtcNow.ToString("O");
        fields["level"] = logEntry.LogLevel.ToString().ToLowerInvariant();
        fields["logger"] = logEntry.Category;
        fields["message"] = logEntry.Formatter(logEntry.State, logEntry.Exception);
        if (logEntry.Exception is not null) fields["exception"] = logEntry.Exception.ToString();
        textWriter.WriteLine(JsonSerializer.Serialize(fields));
    }
}
