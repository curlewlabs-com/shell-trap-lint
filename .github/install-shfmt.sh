#!/bin/sh
# Install the pinned shfmt into $1 and verify its digest, for CI. shfmt is the
# parser the lint reads shell with, so CI runs the version a release was tested
# against rather than whatever a runner image ships.
set -eu

# renovate: datasource=github-releases depName=mvdan/sh
SHFMT_VERSION=v3.15.0
# mvdan/sh publishes no checksum file, so a version bump leaves these stale;
# tools/refresh_shfmt.py downloads each asset and rewrites them.
SHFMT_SHA256_LINUX_AMD64=f2492d84c0608cccadabf7b1f94f0b669352f17c5d19ecac5f1418b6835f5e41
SHFMT_SHA256_LINUX_ARM64=80d76b688845a088c186a33842ab92678de473535e8c4a52a8777d0c69bd435a
SHFMT_SHA256_DARWIN_ARM64=f47c095e05b61181986ae2043ff5025b6b7232ac194a75f519ab3f8e364653a9
case "$(uname -s)-$(uname -m)" in
Linux-x86_64)
	asset=linux_amd64
	sha256=$SHFMT_SHA256_LINUX_AMD64
	;;
Linux-aarch64)
	asset=linux_arm64
	sha256=$SHFMT_SHA256_LINUX_ARM64
	;;
Darwin-arm64)
	asset=darwin_arm64
	sha256=$SHFMT_SHA256_DARWIN_ARM64
	;;
*)
	echo "install-shfmt: no pinned shfmt for $(uname -s)-$(uname -m)" >&2
	exit 1
	;;
esac

dest=$1
mkdir -p "$dest"
curl -fsSL --retry 3 -o "$dest/shfmt" \
	"https://github.com/mvdan/sh/releases/download/${SHFMT_VERSION}/shfmt_${SHFMT_VERSION}_${asset}"
echo "$sha256  $dest/shfmt" | shasum -a 256 -c -
chmod +x "$dest/shfmt"
"$dest/shfmt" --version
