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

## License

See `LICENSE` (MIT).
