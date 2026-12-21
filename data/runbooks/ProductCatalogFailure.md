# Runbook: ProductCatalogFailure

## Description
This runbook covers outages in `productcatalogservice`, the Go-based service responsible for serving product listings and details. Failures here immediately cascade to the frontend homepage and product detail pages, surfacing as widespread HTTP 500 errors.

## Known Quirks & Architecture
* **Go Microservice:** Communicates over gRPC on port `3550`.
* **Cached vs Live:** Product catalog data is loaded from `products.json`. Feature flag `productCatalogFailure` causes methods like `ListProducts` and `GetProduct` to return errors.

## Investigation Steps
1. **Check frontend error symptoms:** Confirm whether frontend HTTP 500 rates have surged:
   `sum by (job) (rate(http_server_request_duration_seconds_count{http_response_status_code="500"}[2m]))`
2. **Inspect distributed traces:** In Jaeger, filter for `service=frontend` and operation `/api/products/` or `hipstershop.ProductCatalogService/ListProducts`. Verify that the child span in `productcatalogservice` fails.
3. **Check product catalog logs:**
   * Run: `docker logs --since 15m product-catalog-service`
   * Check for error logs indicating simulated chaos or parsing errors.
4. **Check flagd and deploy logs:** Check if `productCatalogFailure` was changed in `demo.flagd.json` or if a new version was rolled out.

## Remediation
* **Disable feature flag:** Set `productCatalogFailure` defaultVariant to `"off"` in `demo.flagd.json`.
* **Restart service:** If the Go service hung or crashed, run `docker restart product-catalog-service`.
* **Rollback:** If a catalog schema change or bad deployment occurred, roll back `productcatalogservice` to the previous stable release.

