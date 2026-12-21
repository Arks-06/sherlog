# Runbook: PaymentServiceFailure

## Description
This runbook guides investigation when the checkout flow fails due to payment processing errors originating in `paymentservice`. Symptoms include order placement failures, gRPC status `INTERNAL`, or client errors during checkout.

## Known Quirks & Architecture
* **gRPC Boundary:** `checkoutservice` invokes `paymentservice.Charge` synchronously over gRPC (port `50051`).
* **Failure Modes:**
  1. *Simulated Gateway Rejection:* `paymentServiceFailure` flag causes simulated gateway authorization rejection.
  2. *Unreachable/Port Closed:* A bad code deploy causing syntax errors or server crash prevents the gRPC server from listening.

## Investigation Steps
1. **Verify checkout error rate:** Query Prometheus for gRPC or HTTP 500 rates originating from checkout:
   `sum by (job) (rate(http_server_request_duration_seconds_count{http_response_status_code="500"}[2m]))`
2. **Inspect Jaeger traces for `Charge` spans:** Search for traces in `paymentservice` with tag `error=true`. Observe the span error logs for messages like `"Charge request rejected: Invalid gateway credentials"` or status `INTERNAL`.
3. **Check container logs:**
   * Run: `docker logs --since 15m payment-service`
   * Run: `docker logs --since 15m checkout-service`
4. **Check deployment history:** Review recent deployments for `paymentservice`. Look for credential rotation, webhook updates, or code refactor PRs.

## Remediation
* **Flag rollback:** If `paymentServiceFailure` is enabled in `flagd`, toggle `defaultVariant` back to `"off"` and restart `flagd` + `payment-service`.
* **Deployment rollback:** If caused by a code release (`v2.x.x`), initiate a rollback to the previous stable container tag.

