# Vendoring upstream source

The selected upstreams are currently pinned as Git submodules. To convert those
checkouts into ordinary source directories inside this repository:

1. Open **Actions** in GitHub.
2. Select **Vendor upstream source snapshots**.
3. Choose **Run workflow** on the `main` branch.
4. Wait for the job to finish. It checks out each exact pinned revision, verifies
   the top-level licence notice and GitHub's ordinary-file size constraint,
   replaces gitlinks with tracked files, and commits the vendored snapshot.

The workflow requires repository Actions to be enabled and the workflow token
to have contents-write permission. It can take a while: the selected source
trees are large. The workflow will stop rather than silently omit a file over
95 MiB; such assets need a deliberate Git LFS or exclusion decision.

This operation vendors source snapshots; it does not install dependencies,
combine code into one application, or establish runtime integration. The
AGPL-3.0 desktop reference remains separately located and retains its upstream
licence. Review legal obligations before distributing a combined product.
