# revive-server

Self-hosted backend infrastructure for running old mobile clients whose
original servers are gone. DNS -> gateway (TLS termination) -> per-app
adapter -> content-addressed CDN, in Docker Compose.

## What this is

Reimplementations of dead/old mobile backends (API routes, response
shapes, a media CDN) built from protocol research: decompiled clients,
network captures, and existing public writeups. Think of it the same way
you'd think of a game disassembly project (Sonic's, Pokemon's, etc.) --
it's the *logic*, reconstructed, not anyone's copyrighted asset.

## What this is NOT

- **No client binaries.** This repo ships zero APKs/IPAs, patched or
  otherwise, for any app, ever. "Bring your own legally-obtained client"
  is a hard rule, not a suggestion -- same as every disassembly project
  that wants to stay standing. If you don't have a client, this repo
  can't get you one, and asking won't change that.
- **Not a hosted service.** There is no public instance of this. Every
  deployment is your own: your DNS, your CA, your data. We don't operate,
  moderate, or have visibility into anything anyone runs with this code.
- **Not affiliated with** Vine, musical.ly, TikTok, Snapchat, Instagram,
  or any of their current or former trademark/rights holders. App and
  domain names appear only because the client binaries hardcode them;
  using them here doesn't imply endorsement, ownership, or official status.

## Scope: preservation vs. research

Not all adapters in here are the same kind of project, and we're not
going to pretend otherwise:

| App                | Status            | Notes |
|--------------------|-------------------|-------|
| Vine                | Dead service       | Full adapter: auth, timelines, posts, likes, comments, follows |
| musical.ly (pre-2018 redesign) | Dead service | Full adapter: `aweme/v1/*` routes, login, feed, follow graph |
| Snapchat            | **Live service**   | Traffic-logging stub only. Not a functioning backend. Exists to study TLS/pinning on an old client version. **Never point real credentials at this.** |
| Instagram           | **Live service, not started** | Placeholder in the roadmap only |

If you fork this to build out the live-service adapters further: keep
them off any network a real device with real credentials might reach, and
don't make them convincing enough to be mistaken for the genuine login
flow. A revived backend for a dead service can't hurt anyone. One that
looks like a live service's login screen can.

## Setup

See `cdn/QUICKSTART.md` and `cdn/GATEWAY.md`. Short version:

```
export INTERNAL_TOKEN=something-real
bash certs/gen_certs.sh
docker compose up --build
```

Then point a device's DNS at this machine, install `certs/ca.der` as a
trusted CA (see GATEWAY.md for the Android/iOS specifics -- iOS needs an
extra step under Certificate Trust Settings), and launch your
legally-obtained client.

### Certificate pinning

Some clients pin certs and will reject the private CA even once it's
trusted. `cdn/PATCHING.md` documents patching cert pins out of your own
local APK copy and re-signing it with your own key (`certs/apk.pem`/`.key`,
see `certs/gen_certs.sh`). That's a patch to *your own binary, which you
already own a copy of*; we still don't distribute the patched output.

## Security notes if you deploy this for anyone beyond yourself

- The CA from `gen_certs.sh` is name-constrained to the domains in its
  `APPS` list -- it cannot mint trusted certs for arbitrary sites, but it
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

See `LICENSE` (MIT). Code only -- the license covers what's in this repo,
not anyone's client binary, trademark, or copyrighted media that might
pass through a deployment of it.
