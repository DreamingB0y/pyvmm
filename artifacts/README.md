# Generated artifacts

This directory stores local build and test artifacts. Large binaries are not
tracked by Git.

The repository keeps only the verified Linux configuration:

- `linux-6.18.40.config`

Typical generated files include `bzImage-*`, `vmlinux-*`, BusyBox initramfs
archives, nested-virtualization initramfs archives, and temporary test keys.
Rebuild them by following
[`docs/migration-ubuntu-26.04.md`](../docs/migration-ubuntu-26.04.md).

If prebuilt images are published, attach them to a versioned GitHub Release
with SHA-256 checksums instead of committing them to the repository. Never
publish `l1_ssh_key` or any other private key.
