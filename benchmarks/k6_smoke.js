import http from "k6/http";
import { check, sleep } from "k6";

// Smoke/load test for a locally running server.
//
//   k6 run benchmarks/k6_smoke.js
//   BASE_URL=http://127.0.0.1:8000 k6 run benchmarks/k6_smoke.js
//   COLD=1 k6 run benchmarks/k6_smoke.js   # bypass the Redis cache
//
// Recommendation requests persist ScoringRun audit rows by design, so expect
// the database to grow during a run. Use `COLD=0` (the default) to exercise
// the cached path.

const BASE_URL = __ENV.BASE_URL || "http://127.0.0.1:8000";
const COLD = __ENV.COLD === "1";
const DRIVER_IDS = (__ENV.DRIVER_IDS || "1,2,3,4,5,6,7,8,9,10")
  .split(",")
  .map((value) => Number(value.trim()))
  .filter((value) => Number.isInteger(value) && value > 0);

export const options = {
  scenarios: {
    recommendations: {
      executor: "constant-vus",
      vus: Number(__ENV.VUS || 10),
      duration: __ENV.DURATION || "30s",
      exec: "recommendations",
    },
    optimize: {
      executor: "shared-iterations",
      vus: 1,
      iterations: 1,
      startTime: "5s",
      exec: "optimize",
      tags: { scenario: "optimize" },
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    "http_req_duration{scenario:recommendations}": ["p(95)<300"],
    "http_req_duration{scenario:optimize}": ["p(95)<10000"],
  },
};

export function setup() {
  const response = http.post(
    `${BASE_URL}/api/v1/auth/token/`,
    JSON.stringify({ email: "demo@example.com", password: "demo12345" }),
    { headers: { "Content-Type": "application/json" } },
  );
  check(response, { "login succeeded": (r) => r.status === 200 });
  return { token: response.json("access") };
}

export function recommendations() {
  const driverId = DRIVER_IDS[Math.floor(Math.random() * DRIVER_IDS.length)];
  const suffix = COLD ? "&cache=0" : "";
  const response = http.get(
    `${BASE_URL}/api/v1/drivers/${driverId}/recommendations/?k=10${suffix}`,
    { tags: { scenario: "recommendations" } },
  );
  check(response, {
    "status is 200": (r) => r.status === 200,
    "has results": (r) => Array.isArray(r.json("results")),
  });
  sleep(0.2);
}

export function optimize(data) {
  const response = http.post(
    `${BASE_URL}/api/v1/dispatch/optimize/`,
    JSON.stringify({ driver_ids: DRIVER_IDS.slice(0, 5) }),
    {
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${data.token}`,
      },
      tags: { scenario: "optimize" },
    },
  );
  check(response, {
    "status is 200": (r) => r.status === 200,
    "has optimal plan": (r) => r.json("optimal") !== null,
  });
}
