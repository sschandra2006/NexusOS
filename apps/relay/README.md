# NEXUS Cloud Relay (Cloudflare Workers + D1)

Store-and-forward HTTPS command mailbox for NEXUS Mobile:
- **Zero AI models** and **zero vault secrets** in the cloud.
- Phone submits commands over HTTPS even when your PC is **OFF** (and phone mic works over HTTPS!).
- Desktop pulls queued commands automatically on startup (**Start Check**) and every 20 s via outbound-only HTTPS (zero open firewall ports).

## Deploy in 4 Commands

```bash
cd apps/relay
npx wrangler d1 create nexus-relay-db
# Paste the returned database_id into wrangler.jsonc
npx wrangler d1 execute nexus-relay-db --remote --file=./schema.sql
npx wrangler secret put MOBILE_TOKEN
npx wrangler secret put DESKTOP_TOKEN
npx wrangler deploy
```

Generate two separate high-entropy tokens (for example `python -c "import secrets; print(secrets.token_urlsafe(32))"`).

## Connect NEXUS Desktop & Phone
1. **Desktop:** Open NEXUS **Dashboard** → **NEXUS Mobile & Store-and-Forward Cloud Relay** → paste your Worker URL (`https://nexus-relay.<you>.workers.dev`) and `DESKTOP_TOKEN` → click **Save Relay** (stored in Windows Credential Manager).
2. **Phone:** Open `https://nexus-relay.<you>.workers.dev` on your phone browser → tap **Pair Key** → enter `MOBILE_TOKEN` → **Add to Home Screen**.
