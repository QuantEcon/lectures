# Contributing

How this repository is laid out, and what each tool does, is in [README.md](README.md); the rules for a site's folder are in [sites/README.md](sites/README.md). This page says how to propose a change to a lecture, what runs on a pull request, and what its previews show.

## Proposing a change to a lecture

**Where a lecture is edited.** The pool, `lectures/`, holds each lecture once, as `lectures/<slug>.md`, however many sites list it. A lecture is edited here once its series has cut over, when its entry in [`sync/ledger.yml`](sync/ledger.yml) says `canonical: pool`. Until then it is edited in its series' own repository (the entry's `canonical:` names the series), and the nightly refresh brings the change here. A pull request that edits such a lecture's copy here fails the drift-check (`pool-edited`), which names the series. As of 9 December 2026 only dp has cut over, and dp owns no lecture; programming is next (QuantEcon/project-monorepo#86).

**The change.** Work on a branch of this repository if you can push to it, or on a fork, and open a pull request to `main`.

- **The lecture** is `lectures/<slug>.md`. Its own files (figures, data, includes) are in `lectures/_static/<slug>/`, and it refers to them file-relative: `_static/<slug>/figure.png`, never `/_static/...`. A file in another lecture's folder is not used from there: copy it into your lecture's folder (pool-check's `asset-owner` rule names the file and the place). A shared file, in `lectures/_static/_shared/`, is used as it is; other lectures use it too, so a change to it is @mmcky's to review.
- **A new lecture** is a new `lectures/<slug>.md`, listed in the `_toc.yml` of each site that publishes it, `sites/<key>/_toc.yml`, with a line in `CODEOWNERS` that gives it the owners of its series' lectures. `CODEOWNERS` is generated, never edited by hand: run `tools/codeowners --write` and commit what it writes (pool-check fails a pull request whose `CODEOWNERS` differs). A site's own pages, configuration and branding are in `sites/<key>/` ([sites/README.md](sites/README.md)).
- **A reference** goes in the bibliography, `lectures/_static/quant-econ.bib`, in the same pull request ([Adding a reference](#adding-a-reference), below).

**Review and merge.** GitHub asks the code owners ([`CODEOWNERS`](CODEOWNERS)) for a review: for a lecture of a series that has cut over, its series' owners as `tools/codeowners` names them (programming's are @mmcky alone for now); for the rest, @mmcky. The check to read is `all-checks` (below). Branch protection on `main` is the owner's to set, and `main` has none as of 9 December 2026; the plan (QuantEcon/project-monorepo#83) is that a merge needs `all-checks` green, the branch up to date with `main` (the pull request's "Update branch" button) and a code owner's approval.

## What runs on a pull request

| Workflow | When | What it checks |
| --- | --- | --- |
| [`all-checks.yml`](.github/workflows/all-checks.yml) | every pull request, and every push to `main` | waits for every other workflow run on the commit and passes only when each passed (or nothing else ran): the one check branch protection is to require |
| [`pool-check.yml`](.github/workflows/pool-check.yml) | the pull request touches the pool, the sites, the environment list, the ledger, the manifest, `sync/bib.yml`, `CODEOWNERS` or the tools it runs | the pool's and the sites' rules (`tools/pool-check`), the `_shared/` index, that `CODEOWNERS` is what `tools/codeowners` writes, and the bibliography (`tools/bib-merge --check-pr`, [Adding a reference](#adding-a-reference)) |
| [`tests.yml`](.github/workflows/tests.yml) | it touches `tools/`, a site's `site.yml` or the workflows the tests read | `tools/tests` |
| [`site-build.yml`](.github/workflows/site-build.yml) | it touches the pool, the sites or an input of the build | builds each site the change reaches, strictly: its HTML, and the notebooks and the PDF it publishes. Then it previews each site it built (below) |
| [`drift-check.yml`](.github/workflows/drift-check.yml) | it touches `lectures/`, `sync/` or `tools/` | that the pool still equals its sources: each lecture whose series has not cut over equals that series' copy (`pool-edited` if not), and the bibliography step (`tools/bib-merge`): what tonight's import from the series not yet cut over, and the tidy, would do to the bibliography. On a pull request it reports only: no issue, no refresh, never red |

A lecture's change builds the sites whose `_toc.yml` lists it, and a site's own file builds that site; [README.md](README.md) says which paths build which sites. Every workflow but `all-checks` is path-filtered, so a pull request gets only the checks its change reaches, and `all-checks` is the one that always runs. Until branch protection requires it, a red check does not stop a merge, so read `all-checks` before you merge. It reads the other runs once, when they have all finished: if you re-run a failed check after that, re-run `all-checks` too.

## Adding a reference

The bibliography every site cites is one file, `lectures/_static/quant-econ.bib`. Add or correct an entry there, in the pull request that cites it, by hand: there is no tool to run. Write it as the QuantEcon manual says ([Writing a bibliography entry](https://manual.quantecon.org/styleguide/references.html#writing-a-bibliography-entry)): one entry per key, the fields its type needs (an `@article`'s `journal`, a `@book`'s `publisher`), names joined by `and`, a bare DOI, and no comments. Cite it in the lecture as `` {cite}`key` `` or `` {cite:t}`key` ``.

pool-check.yml's `bibliography` job (`tools/bib-merge --check-pr`) checks the file against your pull request's base (`main` as the run merged your branch with it) and fails only on what your change introduced, each problem an annotation on its file and line that says what to do: an entry it cannot read, a key twice or equal to another but for case, a comment, an entry that breaks the house style's substance or that the nightly tidy could not rewrite as it reads, a key a lecture cites with no entry, or a ruling `sync/bib.yml` may not hold. These are notes, never failures: a problem already on `main`; what the nightly tidy will do to your entry (drop a `month`, write a page range with `--`, lay it out one field per line, in key order), so you need not do it yourself; an entry you add whose DOI, or title and year, match another key's (cite that one instead, if it is the same work); and a change to an entry a series not yet cut over also holds, which stands, and which the nightly holds for a maintainer if that series later changes its copy. A site that cites a key names the file in its `_config.yml` and lists a references page (pool-check's `site-bib`).

Each night `tools/bib-merge` imports the entries of the series not yet cut over and tidies the file, and its changes come as part of the drift-check's refresh pull request, which lists what it added, updated, removed, collapsed, tidied and held ([README.md](README.md), "The bibliography").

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
