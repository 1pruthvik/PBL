# Power Automate: coverage recommendation flow

The Nest.js API can emit a server-to-server event each time the user selects **Find my best spot**. The browser never receives the flow URL. The API posts to `POWER_AUTOMATE_WEBHOOK_URL` (set locally in the API environment; in AWS, store it in Secrets Manager and pass the secret ARN to Terraform).

## Create the flow

1. In Power Automate, create an **Automated cloud flow** with the **When an HTTP request is received** trigger.
2. Paste the schema below into the trigger's **Request Body JSON Schema** field and save the flow once to generate its HTTP POST URL.
3. Add an action such as **Send an email (V2)** or a Teams message. Use dynamic values from `layout`, `improvementDb`, and `coveragePercent`; keep this flow private to your account/tenant.
4. Locally set `POWER_AUTOMATE_WEBHOOK_URL=<flow URL>` before starting the API. For AWS, create an AWS Secrets Manager secret containing only the URL, then set `power_automate_secret_arn` in Terraform.
5. Trigger **Find my best spot**. The API posts `wifi_yahan.recommendation`, the layout, router coordinates, predicted dB improvement, and coverage estimate. A missing URL is a normal no-op; simulation still works.

```json
{
  "type": "object",
  "properties": {
    "event": { "type": "string" },
    "occurredAt": { "type": "string" },
    "layout": { "type": "string" },
    "router": {
      "type": "object",
      "properties": {
        "x": { "type": "number" },
        "z": { "type": "number" },
        "floor": { "type": "number" }
      }
    },
    "improvementDb": { "type": "number" },
    "coveragePercent": { "type": ["number", "null"] },
    "rooms": { "type": ["array", "null"] }
  }
}
```

**Security:** the trigger URL is a bearer secret. Do not commit it, paste it into Angular/browser settings, or share flow run history outside the intended audience. In production, restrict who can edit the flow and periodically rotate its trigger URL.
