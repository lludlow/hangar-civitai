# Hangar Civitai Importer

Archive [Civitai](https://civitai.com) models in your own [Hangar](https://github.com/hangar-hub/hangar) instance. Paste a model link, select the releases you want, and the importer creates a private repository with verified weights, a model card, source metadata and local previews.

Runs as a single Docker container alongside an existing Hangar server. No Unraid, GPU, ComfyUI installation or direct access to Hangar storage required.

## Stable release

Download the [latest GitHub Release](https://github.com/lludlow/hangar-civitai/releases/latest) for a standalone Compose file pinned to the tested image digest, a configuration template and checksums. Follow the release notes to install without cloning the repository.

## Docker image

[GitHub Container Registry](https://github.com/lludlow/hangar-civitai/pkgs/container/hangar-civitai) hosts a multi-platform image for Linux AMD64 and ARM64. Docker selects the matching architecture.

```sh
docker pull ghcr.io/lludlow/hangar-civitai:latest
```

Compose uses this image by default. Only a published GitHub Release triggers a Docker build. The `latest` tag follows stable releases. For a local build, see [deployment options](docs/deployment.md#image-selection).

## What gets archived

One repository per model. Each imported version has a `civitai-<version-id>` tag. The latest imported release by publication date stays on `main`. Importing an older release later uses a separate branch.

```text
your-namespace/12345-example-model
├── README.md          # Model card, trigger words, release notes and usage hints
├── LICENSE.md         # Source permission fields recorded at import
├── civitai.json       # Model metadata
├── version.json       # Release metadata
├── manifest.json      # IDs, original filenames, SHA-256 hashes and classifications
├── weights/
│   └── 67890-example.safetensors
└── previews/
    ├── 001.webp
    └── 001.json       # Generation details where available
```

- Import up to 20 links or model IDs at a time. A `modelVersionId` query parameter preselects that release.
- Review estimated sizes, base models and file types before downloading. All supported weight variants of a selected release are included.
- Retry failed jobs and resume partial downloads when the remote server supports byte ranges. The SQLite queue survives restarts.
- Keep Civitai and Civitai Red credentials separate or use a shared key. Public downloads work without a Civitai key.

## Quick start from the main branch

You need Docker with Compose v2 or newer and a running Hangar server. Tested against Hangar 1.4.2. In Hangar, open **Settings → Tokens** and create a **write** token for a user who can create private repositories in your chosen namespace.

```sh
git clone https://github.com/lludlow/hangar-civitai.git
cd hangar-civitai
cp .env.example .env
chmod 600 .env
```

Edit `.env` before starting. Replace the example values below. The importer password is a new, independent password. Generate one with `openssl rand -hex 24` or a password manager.

```dotenv
HANGAR=https://hangar.example.org
HANGAR_NAMESPACE=your-hangar-username
HANGAR_TOKEN=your-hangar-write-token
IMPORTER_PASSWORD=your-random-password
ORIGIN=http://localhost:18081
```

**Use a Hangar URL reachable from inside the container.** The importer must also reach the URLs Hangar advertises for uploads. Inside a container, `localhost` refers to that container. See [networking examples](docs/deployment.md#networking) for a shared Docker network or a remote host.

```sh
docker compose config -q
docker compose up -d
docker compose ps
```

Open [http://localhost:18081](http://localhost:18081) and sign in as **admin** with your importer password. The default binding only accepts connections from the Docker host. For a server on another machine, [configure the browser origin and binding](docs/deployment.md#networking).

## First import

1. Open **Settings** and select **Test connection**. Without a key, expect **Public access**. For account-restricted downloads, create a key in [Civitai account settings](https://civitai.com/user/account), test it, then select **Save settings**.
2. Paste a Civitai model link and choose **Review versions**. Select releases and decide whether to include still images.
3. Choose **Import**. Follow the queue, then use **Library → View files** to open the tagged revision in Hangar. Sign in to Hangar with an account that can read the private repository.

The importer checks SHA-256 before upload. Completed version IDs are skipped across sites. Changing preview preferences or upstream metadata does not rewrite an existing tag.

## Scope and safety

This is a single-operator service. Anyone with importer access can queue downloads and change site credentials. Keep it private and use HTTPS off localhost. See the [deployment and operations guide](docs/deployment.md) for secrets, backups, troubleshooting and a plain Docker command.

Only still-image previews are archived. Video previews, training data, automatic synchronization and copying weights into ComfyUI are outside the current scope. SafeTensors header inspection supplies advisory folder hints. Unknown layouts fall back to source metadata. The importer never loads a model. A matching checksum verifies the download, not whether a file is safe to execute.

Follow the creator's terms and site access rules. Model descriptions and preview metadata may contain sensitive material. Missing license information grants no additional rights.

## Development

```sh
docker build -t hangar-civitai:test .
docker run --rm hangar-civitai:test python -m unittest -v
```

Tests use local fixtures and mocked HTTP requests. No account keys are needed. For a live check, use a disposable namespace and a small public model you are permitted to download. Verify the tagged weight against its manifest after recreating the importer.

## License

[Apache-2.0](LICENSE) covers the importer code. Hangar, Civitai content and imported models retain their own licenses and terms. This is an independent project.
