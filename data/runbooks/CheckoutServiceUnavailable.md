# Runbook: CheckoutServiceUnavailable

## Description
This runbook covers critical checkout outages where `checkoutservice` fails to communicate with downstream microservices (most commonly `paymentservice` or `shippingservice`) due to transport-level connection failures (`connection refused` or `status Unavailable`).

## Known Quirks & Architecture
* **Connection Refused vs Application Error:** An application error returns gRPC status codes like `InvalidArgument` or `Internal`. Transport failure (`dial tcp: connection refused`) indicates the downstream container has crashed, is not listening on the expected port, or was deployed with broken socket initialization.
* **Bad Code Deploys:** Often caused by a regression in async listener initialization or bad configuration.

## Investigation Steps
1. **Inspect error logs in checkoutservice:**
   `docker logs --since 15m checkout-service | grep -i "connection refused"`
   Look for the target hostname and port (e.g., `paymentservice:50051`).
2. **Check target container status:** Run `docker ps` to verify if the downstream container is alive, restarting in a crash loop, or healthy.
3. **Inspect Jaeger traces:** Look for root spans that terminate abruptly with `error: dial tcp: connection refused`.
4. **Query deploy history:** Inspect recent deployments for the target service (`paymentservice`). A code release without config diff often points to a code bug.

## Remediation
* **Rollback deployment:** Initiate an immediate rollback of the culprit downstream service to its previous stable release version.
* **Restart service:** If the process deadlocked during startup, attempt `docker restart <container>`.

