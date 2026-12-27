# Maintaining the living portfolio

The profile opens with a painted wall of 52 diamonds, one for each week of public GitHub activity. Below it come the projects, three paths into the work, the research and a short biography. [The updater](../tools/update_portfolio.py) writes the wall, the projects and the table of sources. The rest of the README is handwritten.

## Where to make a change

| Change | Source |
| --- | --- |
| A project's name, question, answer, technology, order or featured status | Edit its entry in [projects.json](../portfolio/projects.json). |
| Removing a public project or making it private | Edit its entry in [projects.json](../portfolio/projects.json) and delete its record from [the public snapshot](../portfolio/snapshot.json). The updater stops while the snapshot holds data about a project that is no longer public. |
| The name or introduction in the header | Edit `profile` in [projects.json](../portfolio/projects.json), in English and Arabic. A new name also needs new outlines in [lettering.json](../portfolio/lettering.json). |
| A first step, a pinned source file or the Bidaya screenshot | Edit [showcases.json](../portfolio/showcases.json) and the corresponding file in [assets/showcases](../assets/showcases/). |
| Contact links, measurements, research or biography | Edit the [README](../README.md) outside the generated blocks. |
| The wall, the small diamonds or the generated layout | Edit [the updater](../tools/update_portfolio.py) and run it. It keeps six SVGs in `assets/portfolio/` and removes any others there. |
| Weekly activity, live demos, releases or workflow results | Refresh [the public snapshot](../portfolio/snapshot.json) through the updater. |

The generated blocks are `header`, `projects` and `sources`. Each one sits between `<!-- name:start -->` and `<!-- name:end -->`. A missing, repeated or reversed marker stops the update.

Keep `name="paths"` on **Check the evidence**. Browsers keep only one `<details>` open among those that share a name, so the three paths work like tabs. When you update the ServeDoctorBench measurement there, check the hardware, request count, warm-ups, range and mean against [the case study](research/servedoctorbench-case-study.md).

Keep the page short. With every path closed, it should stay under 1,500 pixels tall in a 1,280-pixel window. A project row takes two lines there when its name and question stay under about 110 characters and its answer under about 100.

## Read the wall

A diamond gains a layer at 1, 4, 10 and 20 contributions in a week. A quiet week keeps a plain diamond with a dot. The strokes above the wall count the weeks, and a longer stroke marks the first week that starts in a month.

The weekly totals come from GitHub's contribution calendar. The token in GitHub Actions sees public contributions only. A personal token can also count private ones, so refresh without `GITHUB_TOKEN` on your own computer. GitHub then refuses the calendar request, and the wall keeps its last saved weeks.

Visitors whose browser lists Arabic among its languages see the name and introduction in Arabic. Everyone else sees English, and so does Chrome before version 147. The wall paints itself once, and visitors who prefer reduced motion see it finished.

## Add a public project

For automatic inclusion, add the **`portfolio-profile`** topic to a public repository owned by `Abdulrahman-S-Asiri`. The updater uses its GitHub description as the answer. It excludes forks, archived discovery candidates and the profile repository. After a successful discovery check, removing the topic removes the automatic entry.

To write its question, answer and technology yourself, register it explicitly. This takes precedence over topic discovery.

```json
{
  "id": "example-project",
  "name": "Example project",
  "visibility": "public",
  "repository": "example-project",
  "question": "What does it help you do?",
  "summary": "A specific, factual answer.",
  "stack": ["Python"],
  "featured": false
}
```

IDs use lowercase letters, digits and hyphens and must be unique. Featured projects come first, and each group keeps its order in the file.

**Open demo** and the painted diamond appear when the repository has GitHub Pages turned on. The link opens `https://abdulrahman-s-asiri.github.io/<repository>/`, so check that this page works.

An entry in `showcases.json` fills the paths below the projects:

```json
"example-project": {
  "first_step": "Open the notebook and run its cells in order.",
  "sources": [
    {"label": "Example notebook", "path": "blob/<40-character-commit-SHA>/example.ipynb"},
    {"label": "Price loader", "path": "blob/<40-character-commit-SHA>/src/loader.py#L22"}
  ]
}
```

`first_step` tells visitors what to do first under **Run something now**. The sources appear under **Read the code**. Pin each one to a full commit, and match its label to what the file or line does. The first notebook also gets an **Open in Colab** link. An optional `image` needs an `image_width` and a `caption`, which becomes its alternative text.

## Private work

Set `visibility` to `summary-only`, omit `repository`, and record the approval or previously public scope in `publication_basis`. The page shows only the name. The registry itself is public, so review the summary with the same care. The updater queries only public project entries. The current Stock Agents, CodeForge and Stock_101 summaries are based on descriptions already published in the profile. [Earlier public README](https://github.com/Abdulrahman-S-Asiri/Abdulrahman-S-Asiri/blob/5c0dddf46666c4f00a4a45c5836f08a2e8dc79ec/README.md)

## Read the source and release records

**Check the evidence** lists the last push, the latest stable release and the latest completed workflow on the default branch of each public project. Each check date is in UTC. The run link identifies the specific workflow, conclusion and date, and describes that workflow only.

| Status | What readers see |
| --- | --- |
| Current | The last successful check and verified repository links. Registered archived projects retain an archive label. |
| Cached | A temporary failure or rate limit preserves the last verified public record and its original date. |
| Unavailable or unchecked | A registered project keeps its row and shows that its source is unavailable. The updater hides its links, screenshot and supporting sources. Automatically discovered projects appear only while a verified or previously cached public record is available. |
| No stable release or completed workflow | The source responded without a matching release or run. A failed optional check has its own verification message. |

If repository discovery fails, the updater marks the list stale and rechecks previous candidates individually. A temporary outage preserves the last verified public description, link and check date. If an individual repository has become private, inaccessible or redirected, the updater removes its discovered entry, description and source record from the README and the newly generated snapshot. Rendering an older snapshot offline also omits any automatically discovered entry already recorded as unavailable.

The `Refresh portfolio` workflow is scheduled for minute 17 of each UTC hour. It also runs on the configured pushes to `main` and on manual dispatch. GitHub delays scheduled runs: in late December 2026 they arrived 4 to 10 hours apart. Unchanged output produces no commit. [Refresh workflow](../.github/workflows/update-portfolio.yml)

## Request an immediate refresh

Run **Refresh portfolio** from the profile's Actions tab. A source repository can also send a `repository_dispatch` event to request a refresh after a release. The updater fetches the evidence from GitHub and ignores the event payload.

```text
POST /repos/Abdulrahman-S-Asiri/Abdulrahman-S-Asiri/dispatches
{"event_type":"portfolio-update"}
```

For cross-repository dispatch, use a GitHub App or fine-grained token scoped to the destination with **Contents: write**, stored as an Actions secret. The scheduled workflow needs no credential in the source repository. [Dispatch endpoint](https://docs.github.com/en/rest/repos/repos#create-a-repository-dispatch-event) · [GitHub token scope](https://docs.github.com/en/actions/concepts/security/github_token)

## Reproduce and review a change

From the repository root with Python 3.13 or later, run the following offline checks. The render command writes the managed files. The final command verifies that the checked-in README blocks, snapshot and generated SVGs match the inputs.

```text
python -m unittest discover -s tests -v
python tools/update_portfolio.py
python tools/update_portfolio.py --check
```

To request new public metadata, run `python tools/update_portfolio.py --refresh` without `GITHUB_TOKEN`. GitHub Actions supplies its own token during the scheduled refresh. The updater limits response sizes, refuses redirects and suppresses remote payloads in its logs.

Review the complete README at desktop and phone widths in both GitHub themes. Open each path, follow its pinned links, and check the image alternatives and the Bidaya screenshot. Verify that regenerated output preserved all hand-authored content outside the markers.

Pull requests run the read-only **Portfolio checks** workflow. The refresh job tests before publication, verifies the render afterward and stages only generated paths. Its default-branch guard and concurrency group limit automatic writes. Revert the relevant commit to restore a previous version. [Portfolio checks](../.github/workflows/portfolio-ci.yml)
