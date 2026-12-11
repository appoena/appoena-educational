FROM mcr.microsoft.com/dotnet/sdk:10.0 AS build
WORKDIR /src
COPY Shipping.csproj .
RUN dotnet restore Shipping.csproj
COPY Program.cs StructuredConsoleFormatter.cs ./
RUN dotnet publish Shipping.csproj -c Release -o /out --no-restore

FROM mcr.microsoft.com/dotnet/aspnet:10.0
# RUN apt-get update \
#     && apt-get install -y --no-install-recommends curl \
#     && rm -rf /var/lib/apt/lists/*
# RUN mkdir -p /opt/datadog \
#     && mkdir -p /var/log/datadog \
#     && TRACER_VERSION=3.59.0 \
#     && curl -LO https://github.com/DataDog/dd-trace-dotnet/releases/download/v${TRACER_VERSION}/datadog-dotnet-apm_${TRACER_VERSION}_amd64.deb \
#     && dpkg -i ./datadog-dotnet-apm_${TRACER_VERSION}_amd64.deb \
#     && rm ./datadog-dotnet-apm_${TRACER_VERSION}_amd64.deb
WORKDIR /app
COPY --from=build /out .
ENV ASPNETCORE_URLS=http://+:8006
EXPOSE 8006
ENTRYPOINT ["dotnet", "Shipping.dll"]
