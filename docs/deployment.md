# Deployment and operations

The importer uses Hangar's Hugging Face-compatible API. It needs no Docker socket, privileged mode, host GPU or shared model directory. Run one worker container per state volume. Use a Linux container runtime, including Docker Desktop in Linux container mode.

## Image selection

The [GitHub Actions workflow](../.github/workflows/test.yml) tests Linux AMD64 and ARM64 before publishing to `ghcr.io/lludlow/hangar-civitai`. Pull requests run Python tests without building images. Merges and tag pushes do not start Docker builds.

- `latest` tracks the most recently published stable GitHub Release.
- `sha-<full Git commit SHA>` identifies a published commit.
- Publishing a GitHub Release triggers the build and publishes its version tag. Prereleases leave `latest` unchanged.

To pin a build, set `IMPORTER_IMAGE` in `.env` to a full image reference, such as `ghcr.io/lludlow/hangar-civitai@sha256:<index-digest>`. For a local build from the checkout, set `IMPORTER_IMAGE=hangar-civitai:local` and run `docker compose up -d --build --pull never`.

## Stable releases

After publishing the image, the workflow attaches deployment files to the [GitHub Release](https://github.com/lludlow/hangar-civitai/releases). The attached Compose file has no local build context and uses the published digest directly. The `IMPORTER_IMAGE` setting applies only to the repository checkout.

To upgrade a release install, back up the old Compose file, check the new release notes and verify the downloaded assets in a temporary directory. Replace only `compose.yaml` in your original project directory, keep your existing `.env` and run `docker compose up -d`. Keeping the same project name preserves the named volumes.

## Configuration

| Setting | Purpose |
| --- | --- |
| `HANGAR` | Hangar API origin, including the scheme and nonstandard port. Use its advertised server URL when possible. |
| `HANGAR_PUBLIC_URL` | Optional browser URL for Hangar links. Defaults to `HANGAR`. This only changes links. |
| `HANGAR_NAMESPACE` | Personal username or organization where the token can create private repositories. |
| `HANGAR_TOKEN` | Hangar write token. A Hugging Face or Civitai token will not work here. |
| `IMPORTER_PASSWORD` | HTTP Basic password for the importer user `admin`. Use a strong, unique value. |
| `ORIGIN` | Exact browser origin of the importer, including scheme and nonstandard port. Defaults to `http://localhost:18081` in Compose. |
| `BIND_ADDRESS`, `PORT` | Compose host binding, defaulting to `127.0.0.1` and `18081`. The container listens on port 8080. |

Use origin URLs without a path prefix, query string, credentials or trailing slash. Keep the Hangar server, namespace and state volume together. A new server should use a new state volume so old job IDs cannot mask missing imports.

## Networking

**Existing Docker network.** If Hangar advertises `http://hangar:8080`, set that as `HANGAR`. Set `HANGAR_PUBLIC_URL` to the URL your browser uses. To join an existing network called `model-hub`, create `compose.override.yaml` alongside the supplied Compose file.

```yaml
networks:
  default:
    external: true
    name: model-hub
```

**Remote server.** Use the Hangar HTTPS origin reachable from the importer. The simplest private option for accessing the importer remotely is to leave the loopback binding and use `ssh -L 18081:127.0.0.1:18081 user@docker-host`. Open the default localhost URL.

**Reverse proxy.** For a host-based proxy leave the loopback binding in place. Set `ORIGIN=https://import.example.org`, terminate TLS at the proxy and forward to `http://127.0.0.1:18081`. Preserve the original Host, Origin and Authorization headers. Use a dedicated hostname at the root path. Restrict access to trusted operators.

**Direct LAN binding.** Set `BIND_ADDRESS` to a specific host interface address, `PORT` to the desired port and `ORIGIN` to the exact URL users enter. Plain HTTP exposes passwords and keys to network observers. Prefer TLS.

## Plain Docker

Create a private `.env` file containing the five quick-start values. Run from the repository root. Docker's env-file parser does not perform Compose interpolation. Use literal unquoted values.

```sh
docker pull ghcr.io/lludlow/hangar-civitai:latest
docker run -d --name hangar-civitai --restart unless-stopped \
  --env-file .env -p 127.0.0.1:18081:8080 \
  --read-only --tmpfs /tmp:size=256m --cap-drop ALL \
  --security-opt no-new-privileges=true \
  -v hangar-civitai-state:/state \
  -v hangar-civitai-stage:/stage \
  -v hangar-civitai-keys:/run/civitai-keys \
  ghcr.io/lludlow/hangar-civitai:latest
```

## Secrets and storage

The Compose example passes credentials through the environment. Docker administrators can inspect those values. Keep `.env` private. Avoid sharing rendered Compose output or raw logs containing signed URLs. For file-based deployments, omit the matching environment values and set `HANGAR_TOKEN_FILE` and `IMPORTER_PASSWORD_FILE` to read-only mounted paths inside the container. Adjust the required environment entries in the supplied Compose file if using this option. Nonempty environment values take precedence.

| Mount | Contents |
| --- | --- |
| `/state` | SQLite queue, status, version IDs and repository mapping. Use local storage with SQLite-compatible locking. |
| `/stage` | Temporary weights and previews. Allow space for all selected variants in a release plus previews, failed jobs and at least 1 GiB of free space. |
| `/run/civitai-keys` | Civitai credentials in a private plaintext file with mode 0600. Protect backups accordingly. |

Named volumes are initialized by Docker. For bind mounts, make all three directories writable by UID and GID 65532. Limit key-directory access to that account. Stop the importer before backing up state and keys. Back up Hangar separately. Completed weights and cards live in Hangar. Use `docker compose down` without `-v` to preserve volumes.

## Site routing

The importer maps model URLs to the canonical HTTPS APIs. Numeric IDs use civitai.com.

| Input domains | API |
| --- | --- |
| civitai.com, civitai.green, civit.green, civit.ai, civitai.tech | civitai.com |
| civitai.red, civitaired.com, civit.red, civitai.blue, civit.blue | civitai.red |

The shared-key setting sends one credential to both APIs. For different permissions, uncheck it and configure the sites separately. Test connection checks account access with a key or public model access without one. Saving validates changed credentials. Keys are excluded from redirect requests. Model availability still depends on account permissions.

## Maintenance for a Git checkout

```sh
git pull --ff-only
docker compose pull importer
docker compose up -d --no-build
docker compose logs --tail 50 importer
```

- **Invalid host or origin** — match the address bar to `ORIGIN`. Check proxy header forwarding and remember that localhost and 127.0.0.1 are different hosts.
- **Cannot connect to Hangar** — check container DNS, TLS trust and Hangar's advertised upload URLs. A browser link override cannot fix an unreachable upload URL.
- **Permission denied on startup** — verify volume ownership, including any mounted secret files.
- **Access denied during import** — test the relevant site key and check access to that release. Check the Hangar token scope and namespace if the failure occurs during upload.
- **Interrupted transfers** — use Retry in Queue. Partial downloads resume when supported. A preview failure can be retried without images.
- **No previews** — the version may only expose videos. Generation parameters are retained only when returned by Civitai.

The unauthenticated `/health` endpoint checks the background worker. It does not contact external services.
