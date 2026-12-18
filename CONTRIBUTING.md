# Contributing

How this repository is laid out, and what each tool does, is in [README.md](README.md); the rules for a site's folder are in [sites/README.md](sites/README.md). This page says how to propose a change to a lecture, what runs on a pull request, and what its previews show.

## Proposing a change to a lecture

**Where a lecture is edited.** The pool, `lectures/`, holds each lecture once, as `lectures/<slug>.md`, however many sites list it. A lecture is edited here once its series has cut over, when its entry in [`sync/ledger.yml`](sync/ledger.yml) says `canonical: pool`. Until then it is edited in its series' own repository (the entry's `canonical:` names the series), and the nightly refresh brings the change here. A pull request that edits such a lecture's copy here fails the drift-check (`pool-edited`), which names the series. As of 9 December 2026 only dp has cut over, and dp owns no lecture; programming is next (QuantEcon/project-monorepo#86).

**The change.** Work on a branch of this repository if you can push to it, or on a fork, and open a pull request to `main`.

- **The lecture** is `lectures/<slug>.md`. Its own files (figures, data, includes) are in `lectures/_static/<slug>/`, and it refers to them file-relative: `_static/<slug>/figure.png`, never `/_static/...`. A file in another lecture's folder is not used from there: copy it into your lecture's folder (pool-check's `asset-owner` rule names the file and the place). A shared file, in `lectures/_static/_shared/`, is used as it is; other lectures use it too, so a change to it is @mmcky's to review.
- **A new lecture** is a new `lectures/<slug>.md`, listed in the `_toc.yml` of each site that publishes it, `sites/<key>/_toc.yml`, with a line in `CODEOWNERS` that gives it the owners of its series' lectures. `CODEOWNERS` is generated, never edited by hand: run `tools/codeowners --write` and commit what it writes (pool-check fails a pull request whose `CODEOWNERS` differs). A site's own pages, configuration and branding are in `sites/<key>/` ([sites/README.md](sites/README.md)).
- **A reference.** The bibliography, `lectures/_static/quant-econ.bib`, is generated from the series' own files today (`tools/bib-merge`), and a hand edit turns the drift-check's `bibliography` job red. Authors are to add entries by pull request once QuantEcon/project-monorepo#163 lands.

**Review and merge.** GitHub asks the code owners ([`CODEOWNERS`](CODEOWNERS)) for a review: for a lecture of a series that has cut over, its series' owners as `tools/codeowners` names them (programming's are @mmcky alone for now); for the rest, @mmcky. The check to read is `all-checks` (below). Branch protection on `main` is the owner's to set, and `main` has none as of 9 December 2026; the plan (QuantEcon/project-monorepo#83) is that a merge needs `all-checks` green, the branch up to date with `main` (the pull request's "Update branch" button) and a code owner's approval.

## What runs on a pull request

| Workflow | When | What it checks |
| --- | --- | --- |
| [`all-checks.yml`](.github/workflows/all-checks.yml) | every pull request, and every push to `main` | waits for every other workflow run on the commit and passes only when each passed (or nothing else ran): the one check branch protection is to require |
| [`pool-check.yml`](.github/workflows/pool-check.yml) | the pull request touches the pool, the sites, the environment list, the ledger, the manifest, `CODEOWNERS` or the tools it runs | the pool's and the sites' rules (`tools/pool-check`), the `_shared/` index, and that `CODEOWNERS` is what `tools/codeowners` writes |
| [`tests.yml`](.github/workflows/tests.yml) | it touches `tools/`, a site's `site.yml` or the workflows the tests read | `tools/tests` |
| [`site-build.yml`](.github/workflows/site-build.yml) | it touches the pool, the sites or an input of the build | builds each site the change reaches, strictly: its HTML, and the notebooks and the PDF it publishes. Then it previews each site it built (below) |
| [`drift-check.yml`](.github/workflows/drift-check.yml) | it touches `lectures/`, `sync/` or `tools/` | that the pool still equals its sources: each lecture whose series has not cut over equals that series' copy (`pool-edited` if not), and the bibliography step (`tools/bib-merge`): the merged bibliography is as generated and every key a lecture cites is in it. On a pull request it reports only: no issue, no refresh |

A lecture's change builds the sites whose `_toc.yml` lists it, and a site's own file builds that site; [README.md](README.md) says which paths build which sites. Every workflow but `all-checks` is path-filtered, so a pull request gets only the checks its change reaches, and `all-checks` is the one that always runs. Until branch protection requires it, a red check does not stop a merge, so read `all-checks` before you merge. It reads the other runs once, when they have all finished: if you re-run a failed check after that, re-run `all-checks` too.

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
