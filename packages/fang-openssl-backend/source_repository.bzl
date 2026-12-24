"""Retrieve and authenticate one exact source archive before any compilation."""

def _verified_source_impl(ctx):
    version, archive_sha256, primary = ctx.read(ctx.attr._pin).strip().split("\n")
    archive = "openssl-" + version + ".tar.gz"
    url = "https://github.com/openssl/openssl/releases/download/openssl-" + version + "/" + archive
    ctx.download(url, output = "source.tar.gz", sha256 = archive_sha256)
    # This metadata is authenticated by the pinned digest and signer checks.
    # It is never executed or made available to the build action.
    ctx.download(url + ".sha256", output = "published.sha256")
    ctx.download(url + ".asc", output = "source.asc")
    ctx.download("https://www.openssl-library.org/source/pubkeys.asc", output = "pubkeys.asc")

    result = ctx.execute(
        ["/bin/bash", str(ctx.path(ctx.attr._verify)), str(ctx.path(".")), archive_sha256, primary],
        timeout = 60,
        quiet = False,
    )
    if result.return_code != 0:
        fail("OpenSSL source authentication failed: " + result.stderr)

    ctx.delete("auth-keyring")
    ctx.file("BUILD.bazel", 'exports_files(["source.tar.gz", "provenance.txt", "pgp-status.txt"])\n')

verified_openssl_source = repository_rule(
    implementation = _verified_source_impl,
    attrs = {
        "_pin": attr.label(default = Label("//provenance:source-pin.txt"), allow_single_file = True),
        "_verify": attr.label(default = Label("//provenance:verify-source.sh"), allow_single_file = True),
    },
    environ = ["PATH"],
)
