# Contributing

How this repository is laid out, and what each tool does, is in [README.md](README.md); the rules for a site's folder are in [sites/README.md](sites/README.md). This page says what runs on a pull request, and what its previews show.

## What runs on a pull request

| Workflow | When | What it checks |
| --- | --- | --- |
| [`pool-check.yml`](.github/workflows/pool-check.yml) | the pull request touches the pool, the sites, the environment list, the ledger, the manifest or the tools it runs | the pool's and the sites' rules (`tools/pool-check`) and the `_shared/` index |
| [`tests.yml`](.github/workflows/tests.yml) | it touches `tools/`, a site's `site.yml` or the workflows the tests read | `tools/tests` |
| [`site-build.yml`](.github/workflows/site-build.yml) | it touches the pool, the sites or an input of the build | builds each site the change reaches, strictly: its HTML, and the notebooks and the PDF it publishes. Then it previews each site it built (below) |

A lecture's change builds the sites whose `_toc.yml` lists it, and a site's own file builds that site; [README.md](README.md) says which paths build which sites. No check is required to merge, since `main` has no branch protection, so read the checks before you merge.

## Previews

Each site the pull request builds gets a preview on Cloudflare Pages, at `https://pr-<number>.qe-preview-<site>.pages.dev`, and a comment of its own on the pull request, headed `☁️ Cloudflare Preview Ready! (<site>)`, with the address and a link to each changed page the site lists. As soon as a push's run has chosen the sites it reaches, each of their comments turns to `⏳ Cloudflare Preview Building… (<site>)`, and back to Ready when that push's preview has deployed; so a comment never calls an older push ready. The address always shows the newest push that deployed.

- **HTML and notebooks, no PDF.** Cloudflare takes no file over 25 MiB, and the PDFs are up to 68 MiB, so a preview leaves the PDF out, and its "Book (PDF)" link answers 404. The PDF is still built, strictly, as the pull request's check: to read it, download the run's `html-<site>` artefact (kept for 7 days), which has it under `_pdf/`.
- **After every site's build.** The previews start when every site the pull request builds has finished, so a change that reaches intermediate waits for intermediate's build.
- **Addresses.** Cloudflare drops `.html` from a page's address, so `…/mccall_model.html` opens as `…/mccall_model`. An address the preview has no file for answers 404, with a page that says so.
- **A site whose build failed gets no preview.** Its comment stays "Building…" beside the failed check, and its address still shows the last push that deployed. A failure of the strict PDF or notebook build alone does this too: the build keeps a site's HTML only when every step has succeeded.
- **A site a later push no longer reaches** keeps its last preview and comment, which that push doesn't change.
- **Links to another site** go to that site's live pages, as they do on the published sites, not to another preview.
- **A pull request from a fork** runs only once a maintainer approves its run, and gets no preview: a fork's run gets no secrets, so the preview jobs are skipped. A pull request opened by Dependabot gets none either.
- **wrangler deploys from the pull request's checkout,** so a `functions/` folder or a `wrangler.toml` that a pull request adds would deploy with its preview. Only pull requests from this repository, by people who can push to it, reach the deploy.

Previews are the monorepo's own: each series keeps its own previews of its own pull requests until its cutover.
