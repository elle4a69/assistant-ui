---
name: android-sms-gateway-onboarding
description: >-
  Step-by-step onboarding and troubleshooting procedure for connecting a dedicated
  Android phone running the Capcom6 SMS Gateway app to the private sms-gateway-hub
  Fly.io server. Use when registering a new Android SMS gateway device, resolving 401
  or cleartext HTTP errors during sign-up, or retrieving device credentials.
---

# Android SMS Gateway Onboarding (`sms-gateway-hub.fly.dev`)

## Important Context
* The `sms-gateway-hub.fly.dev` web UI only provides **Login** (there is no web-based Sign Up).
* Device registration and credential generation happen **only** from the Capcom6 Android app.
* `sms-gateway-hub` runs in `private` mode (`GATEWAY__MODE=private`), so unauthenticated `POST /api/mobile/v1/device` requests fail with `401`.

## Onboarding Steps (On the Android Device)
1. Retrieve the current Private Token from Fly.io if needed:
   `fly config show -a sms-gateway-hub` (read `env.GATEWAY__PRIVATE_TOKEN`).
2. In the Capcom6 **SMS Gateway** Android app, open **Settings -> Cloud Server**.
3. Set **API URL** to:
   `https://sms-gateway-hub.fly.dev/api/mobile/v1`
   *(Must start with `https://` — `http://` fails with Android cleartext network security errors.)*
4. Paste `GATEWAY__PRIVATE_TOKEN` into **Private Token**.
5. Return to the app's **Home** screen, switch **Local Server** **ON**, and tap **Start**.
6. As soon as you tap **Start**, the app automatically registers the device, generates the **Username** and **Password** on the Home screen, and signs into the cloud server.

## Verification
Check the gateway server logs to confirm device registration succeeded:
`fly logs -a sms-gateway-hub --no-tail`
Confirm `POST /api/mobile/v1/device` returned `201`.
