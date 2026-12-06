# revive-server

Self-hosted backend for running old mobile clients whose
original servers are gone.

## What this is

Reimplementations of dead/old mobile backends built from protocol research: decompiled clients,
network captures, and existing public writeups.

## Scope:
| App                | Status            | Notes |
|--------------------|-------------------|-------|
| Vine                | Dead service       | Full adapter: auth, timelines, posts, likes, comments, follows |
| musical.ly (pre-2018 redesign) | Dead service | Full adapter: `aweme/v1/*` routes, login, feed, follow graph |
| TikTok (August 2018-~early 2020) | Dead? Service| write notes here later |

If you fork this to build out the live-service adapters further: keep
them off any network a real device with real credentials might reach, and
don't make them convincing enough to be mistaken for the genuine login
flow.

## Setup

See `cdn/QUICKSTART.md` and `cdn/GATEWAY.md`. Short version:

```
export INTERNAL_TOKEN=something-real
bash certs/gen_certs.sh
docker compose up --build
```

Then point a device's DNS at this machine, install `certs/ca.der` as a
trusted CA.

### Certificate pinning

Some clients pin certs and will reject the private CA even once it's
trusted. `cdn/PATCHING.md` documents patching cert pins out of your own
local APK copy and re-signing it with your own key (`certs/apk.pem`/`.key`,
see `certs/gen_certs.sh`). That's a patch to do yourself.

## Security notes if you deploy this for anyone beyond yourself

- The CA from `gen_certs.sh` is name-constrained to the domains in its
  `APPS` list; it cannot mint trusted certs for arbitrary sites, but it
  *can* MITM the listed domains for anyone who installs `ca.der`. Don't
  hand that file to someone you wouldn't otherwise trust with your traffic.
- `INTERNAL_TOKEN` guards the CDN's upload/alias/transcode endpoints.
  Change it from the default, and make sure your gateway doesn't proxy
  `/internal/*` on public-facing hosts.
- First login auto-creates an account on every adapter here. Fine for a
  single-user or trusted-friends deployment; add real auth before putting
  this anywhere less trusted.
- Nothing here implements the request-signing schemes real clients use
  (anti-spam params, etc.) -- that's fine for a private server you also
  control the client config for, but don't assume these adapters do any
  integrity checking they don't advertise.

## License

See `LICENSE` (MIT).
