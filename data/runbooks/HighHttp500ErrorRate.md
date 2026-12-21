# Runbook: HighHttp500ErrorRate

## Description
This alert fires when the `frontend` service experiences a high rate of HTTP 500 internal server errors. Because the frontend acts as a proxy/aggregator, 500 errors here usually indicate a downstream dependency failure rather than a bug in the frontend itself.

## Known Quirks & Architecture
*   **Architecture:** The frontend (Next.js) communicates via gRPC to downstream microservices (`productcatalogservice`, `cartservice`, `recommendationservice`, etc.).
*   **Red Herrings:** Do not assume the `frontend` container is crashing or out of resources. Always trace the failing requests down to the specific backend service. 
*   **Flagd Integration:** Downstream services frequently use `flagd` feature flags for chaos testing. A sudden spike in errors often correlates with a feature flag toggle.

## Investigation Steps
1.  **Identify the specific endpoint:** Query `frontend` logs or Jaeger traces to find which HTTP route is returning the 500s (e.g., `/api/products/`, `/cart`).
2.  **Find the downstream dependency:** Look at the traces for the failing route. Identify which downstream gRPC service the frontend is attempting to call when the span errors out.
3.  **Check downstream logs:** Once the downstream service is identified (e.g., `productcatalogservice`), query its logs for the same time window to find the root cause exception.
4.  **Check recent changes:** Query the deployment history (`get_deploys`) for the identified downstream service to see if a recent version bump or config change caused the incident.

## Remediation
*   If the issue is linked to a recent deployment or feature flag change in a downstream service, immediately propose a rollback of that specific service (or flag) to its previous stable state.