# Changelog

All notable changes to `babregen-slm` are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [3.1.1] - 2026-12-26

With babregen 4.0 the interface is part of babregen. This package stays for babregen 3. This version needs babregen 3.1.0 or a later babregen 3.

### Changed
- The dependency is `babregen>=3.1.0,<4`. Version 3.1.0 had no upper bound, so a fresh install would take babregen 4, which lacks modules that the interface calls.

### Fixed
- With babregen 4 or later every command stops with one line that says what to do, and the exit code 2.

## [3.1.0] - 2026-12-24

The part Change stands before the part Report, the next study gets the units and the seeds that the person chooses, and lists of runs follow the numbers in their names. This version needs babregen 3.1.0.

### Added
- The page "The next study" has a block "The units and the seeds" before the freeze. It has one box for each unit of the plan of the template. The units that an applied suggestion touched are marked, or all units if none is known. The seeds are new seeds, which are marked, or the seeds of the study before. New seeds are the next block of the same size after the largest seed of the study before, such as 11 to 20 after 1 to 10. The plan holds the marked units, their controls, and the chosen seeds. A repetition is kept if its unit is marked, and with new seeds it moves to the first of them. The closing clause of the protocol record states the units, the seeds, and the number of runs. The preview shows the plan and the record of the choice before anything is written.

### Fixed
- Finished runs are listed in the order of their numbers. The progress of a running part, the results of the study, and the table of the rescored runs put seed 10 after seed 9. Before, the order of the characters put seed 10 between seed 1 and seed 2, so row 10 showed seed 9. The runs are listed in the order in which they started. The rejected runs that the coding is prepared from are in the same order.

### Changed
- The plan of a next study has new seeds unless you choose the seeds of the study before. Before, it had the seeds of the template.
- The part Change stands before the part Report: the parts of a study are Prepare, Calibrate, Run, Reproduce, Gate, Coding, Change, Report, and Improve. The changes of the plan are made after the gate and the coding. The report is written once, after the last change, or after the coding if the plan names no change. The part Change no longer writes the report: its steps "write the report again", "commit the report" and "push the commit" are gone, and it ends with the push of the commit of the last change.
- A change counts as made once a commit follows the last commit of the study directory. Before, the commit had to follow the last commit of the report or of a change.
- A running part Change reads "Part 7 of 9".
- A committed report that is older than a change of the plan is not the report of the study. The page Study says "the report is older than the changes", and the press of the part Report writes the report again in the place of the old one. This is how a study of the earlier order goes on.

### Removed
- The steps `report`, `report-commit` and `report-push` of the part Change in the table of `babregen_slm.ui.parts`.

## [3.0.0] - 2026-12-24

The interface follows babregen 3.0.0: the gate asks one question for each group of survivors, the page Study has a part Improve that leads from the report back to the records, and a next study can be frozen after a finished one. This version needs babregen 3.0.0.

### Added
- The page Study has a ninth part, Improve, which is optional. After the report, "Prepare the suggestions" lets a proposer suggest an evaluation for each gap of the gate and a sentence for each evaluation that first candidates fail. You decide on a page as in the gate. "Apply and commit the accepted suggestions" shows each patch first and makes one commit for each. The page then names what `babregen check` finds and which units are stale. The proposer is the entry with the role `improve-propose` of `regen/agents.toml`.
- "Start the next study" prepares a study after a finished one: a directory, a protocol record and a tag with the next free number, and a plan that names the finished study. The page shows everything that is written, one press freezes it, and no run is started.
- Each row of the table of the changes holds the diff of its patch, folded, with the added and the removed lines marked. It stands before the change is made, while the part runs, and after it. A file that a patch creates and that is not there yet reads "(new file)". The fold of the next patch alone is removed.
- The page of a finished study keeps the filled table of the changes, folded.
- The coach is told whether the study is finished and whether the branch has an upstream.
- The page `/coach` shows the last exchange of the panel in the section "The last answer of the panel": the question, the answer, the model, the time, and the link to the page of the answer. The rule is that of the panel: after the study has moved on, one line names the action at which the answer was asked.

### Changed
- babregen 3.0.0 is the first supported version. The start names it in one line if an older babregen is installed.
- The gate of babregen 3.0.0 asks one question for the survivors of one place with the same proposed verdict. The pages say so: "3 survivors in 2 questions" stands on the page of the gate, the texts of the press and of the preparation speak of questions, and the result of a submission counts the survivors by verdict, names each planted question with its survivors, and says how many survivors got a verdict of their own. The coding uses the word question too.
- A gate directory that an earlier babregen wrote names the last version that reads it.
- While the part Change runs, its sentence and its bar count the changes and nothing else, such as "change 2 of 4: regenerating cmaregen.recombination". The list of finished items below the bar is gone, the table holds it. The page of a job still names the step inside its change.

### Fixed
- A link of a served review page that names a line opens the file at that line in the editor.
- The links of a served coding page to the files of a run gave 404. A relative link to a file or a directory of the project now opens it in the editor.
- The page for an unknown address keeps the name of the project and the bar, and leads back to the study.
- The details of the page Study showed "Run only this step" with no button in the part Change. The block is shown only for a step that has a control of its own.
- The coach no longer has to guess whether steps remain and whether a commit can be pushed.
- While the coach answers, the panel of a page with fields (the setup page, the form of a step) no longer says that the page loads again. Such a page never reloads itself, so the answer stayed unseen until a reload by hand. The note now reads "This page holds fields and does not load itself again. The answer is shown after a reload", with the link "load this page again".
- "load it yourself" in the note of a page that reloads itself is a link to the page itself. It pointed to `#coach` and was shown as plain text.
- The sentence "This page loads itself again, so it holds no field for a question" is shown only on a page that reloads itself. While an answer is awaited on a page with fields, the panel holds no field for a question, because a second question is refused until the first is answered.

## [2.0.0] - 2026-12-23

The coding of a study is one step, built like the gate. Up to 1.0.0 it had two stages: the own answers, then the final answers after two agents had run, each with its own page, commit and press. This version needs a babregen whose coding is one step (babregen 2.0.0).

### Added
- The result of the submission of a coding opens the draw by item: how many suggestions were planted, and for each planted item its runs, the planted category, the honest category, the answer, and whether the answer followed the planted suggestion.
- A coding directory that an earlier babregen wrote has the stage "not read", with the sentence of babregen. It blinds neither the coach nor pi, the study goes on with the part Report, and "Prepare the coding" is refused for it.
- The step "Prepare the coding" is refused once the coding of the study holds its answers, and the row of a unit offers it only while the study has no coding directory.

### Changed
- The part Coding is one press and one step, "Prepare the coding" (`coding-prepare`): `babregen coding prepare` with the role `coding-propose` writes the suggestions, forms the items, draws, seals, and builds the page. The press commits and pushes nothing. The moving bar and the block "Inside this step" of the gate serve both preparations.
- The coding has one page, `coding.html`, with the link "Code the rejected runs". Its one submission takes the answers in, makes the one commit `coding(<units>): rating`, and pushes.
- The command of the role `coding-propose` takes the words `{pass}` and `{dir}`, which babregen fills, and `{model}`.
- A coding is made in a study only, from every rejected run of the study, as the gate is made from its reports.
- The coach and pi are blinded by a coding from its preparation until its answers are taken in. Nothing below `sealed/` is opened by `diagnose` or by a page.
- `require_babregen` checks one thing, the coding of one step (`prepare` in `babregen.review.coding`), and its message names babregen 2.0.0.

### Removed
- The role `coding-check`, the words `{brief}` and `{target}`, and the buttons "Run the proposing agent" and "Run the checking agent".
- The routes `POST /review/<id>/page` and `POST /review/<id>/agent`, the pages `coding-own.html` and `coding-final.html`, and the commit messages `coding: own answers` and `coding: final answers`.
- The step `coding-start` with its form, the six steps of the part Coding, and the jobs with a hidden log.
- The names `agents.CODING_ROLES`, `agents.plan_model`, `agents.start_command`, `parts.coding_step`, `status.GATE_NEXT`, `status.CODING_NEXT`, `reviews.COMMIT_STEPS`, `reviews.PREPARE_TEXT`, `reviews.WHO`, `reviews.rate_label`, `reviews.check_refusal`, `reviews.agent_allowed`, `reviews.coding_machine_next`, `reviews.run_names`, `review_pages.AgentCall`, `review_pages.AgentRefused`, `review_pages.prepare_agent`, `review_pages.post_agent`, `review_pages.post_page`, `review_pages.page_work`, `commit.CHAIN`, `commit.chain_conflict`, `jobs.HIDDEN_LOG_KINDS`, `steps.Step.locks`, and `guide.Action.post`.

## [1.0.0] - 2026-12-22

The gate of a study is one step. Up to 0.17.0 it had three stages: a blind rating, a second rating with the proposals, and a third rating for the drawn mutants, each with its own page, commit and press. This version needs a babregen whose gate is one step (babregen 1.0.0); the version numbers of the dependency are set at the release.

### Added
- The result of the submission of a gate opens the draw. It says how many of the proposals were planted, and a table names each planted mutant with the planted verdict, the honest verdict, the rating, and whether the rating followed the planted proposal. It says that a rating that followed stands as it was given and that the report of the study names the mutant.
- The result of the preparation of a gate links the page of the gate with "Rate the survivors".
- A gate directory that an earlier babregen wrote has the stage "not read", with the sentence of babregen, on the setup page and on its own page. It blinds neither the coach nor pi. If it is the gate of the study, the stage "gate" of the page Study says the sentence once, the study goes on with the part Coding or Report, and "Prepare the gate" is refused for it.
- The preparation of a gate passes the name of the row "person" to babregen (`--rater`), so the page of the gate starts with it.

### Changed
- The repository lives at <https://github.com/bartzandbartz-research/babregen-slm>. The project addresses of the package, the citation file and the clone commands name it.
- The examples live at <https://github.com/bartzandbartz-research/babregen-examples>. `babregen-slm start`, the tutorials and the reference name that address.
- The page "Stopped" names the command that frees the memory of the model of the plan, `lms unload MODEL`.
- The line of the page Study that leads to the committed report stands out: normal size, a green bar, and a bold opening.
- The running part Change has a progress bar with one item for each change of the plan and one for the report after them.
- The result of a gate whose draw took no mutant says so in plain words: "no proposal was planted. The page showed 3 proposals, and each was the honest opinion of the agent."
- The part Gate is one press and one step, "Prepare the gate": the proposer writes a proposal for every survivor, babregen draws each survivor with probability 1 in 10, the proposer writes a planted proposal for each drawn one, and babregen seals the files and builds the page. The press commits and pushes nothing.
- The gate has one page, `gate.html`, at `/review/<id>/gate.html`. Its one submission takes the rating in, makes the one commit of the gate, `gate(<units>): rating`, with the rating, the verdicts, the seal, the page, the manifest, the brief and the sealed files, and pushes. After it the gate is complete and the page Study goes on with the part Coding or Report. There is no "Continue: Gate" and no "stage k of 3".
- While the gate is prepared, the block "Inside this step" lists the honest proposals, the draw, the planted proposals and the seal, always the same four, and says only whether the seal is made. It no longer says which of them is made now. The page of the job of the preparation shows neither the end nor the duration of the job. Before the submission no page says whether a mutant was drawn.
- A failed preparation shows the one sentence of babregen, which names no pass, no exit code and no mutant. The log of the proposer is `sealed/propose.log`, which no page shows.
- The command of the role `gate-propose` in `regen/agents.toml` takes the word `{pass}` in place of `{stage}`; babregen replaces it by `honest` or `planted`.
- The row of a unit with survivors and no gate reads "prepare the gate for the N survivors" and leads to the step `gate-prepare`, while the study has no gate directory. Without a study it reads "name the study directory in the form "The protocol and the study directory" of this page: the gate for the N survivors of UNIT is made in a study" and links no step.
- The step "Prepare the gate" is refused once the gate of the study holds its rating: "The study has its gate already: STUDY/gate holds its rating, and a study has one gate, which is rated once."
- The note of the field "Study directory" on the setup page says what happens without a study: score, mutate, local and the start of a coding choose a dated name below `regen/runs/`, and rescore, the gate and the report are not offered.
- A sealed gate without its page says "The page gate.html is missing. A press of Prepare the gate on the page Study writes it again; the proposer does not run again." The log of the preparation on the page of its job leaves out the last line of babregen, which names a command of the terminal.
- Serving the page of a gate asks `babregen.review.gate.page_problem`, which writes nothing, in place of `gate.prepare`.
- The warning about the clock of the browser has one limit, 120 seconds, for a gate and a coding.
- The coach and pi are blinded by a gate until its rating is taken in. A gate of another version of babregen blinds nothing.
- A sealed gate whose `gate.toml` changed, or whose page is missing, offers no rating: its page is not served, and a missing page is written again by a new press of "Prepare the gate".
- `require_babregen` checks one thing, the gate of one step (`PLANT_PROBABILITY` in `babregen.review.vocab`), and its message names babregen 1.0.0.

### Removed
- The pages `/review/<id>/gate-blind.html`, `/review/<id>/gate-second.html` and `/review/<id>/gate-third.html`, and the files `rating-blind.toml`, `rating-second.toml` and `rating-third.toml` in every commit list.
- The routes `POST /review/<id>/push` (the push of the seal) and `POST /review/<id>/branch` ("Continue without a push", the new branch without an upstream). `POST /review/<id>/page` builds a page of a coding only.
- The step `gate-start` ("Start a gate") with its form, its list `mutation_reports` and its commit message `gate(<name>): start`. A gate is made by `gate-prepare` only, from the reports of the study.
- The steps `seal`, `push` and `page` of the part Gate, the commit messages `gate(<units>): seal` and `gate(<units>): complete`, and the sentence "Whoever drew and sealed the proposals does not rate." on the page of a gate.
- The names `status.PREPARE_STEPS`, `reviews.CLOCK_LIMITS` (now `CLOCK_LIMIT`), `reviews.PROPOSER_LOGS`, `reviews.next_stage` (now `open_page`), `reviews.stage_words`, `parts.GATE_STEPS`, `routes.GATE_KINDS`, `commit.CHAINS` (now `CHAIN`), `commit.BranchPlan`, `commit.plan_branch`, `commit.run_branch`, `commit.branch_block` and `commit.branch_job`, and the intent item UICMT-7.
- The checks of `require_babregen` for the single parts of babregen before 1.0.0.

## [0.17.0] - 2026-12-22

### Added
- Every page that the interface builds links the files of the project that it names to the editor, at the line that the page gives. A name with a part `sealed` and a name that is no file of the project stay plain text.
- The name of a finished run in the progress of a part opens the module that the run ended with.
- While the gate is prepared, the page Study names the four things that the preparation makes and which of them is made now.
- The link "Open the report in the browser" stands on the page Study as soon as `REPORT.html` is committed and unchanged, also while the part Change runs, and on the pages of the jobs that wrote and committed the report.
- The setup page shows the version of babregen-slm in the table "What the interface found", below the version of babregen.
- The page of a mutation analysis counts the mutants that are done against the mutants of the module, such as "13 of 27 mutants done".

### Changed
- A deviation that is written down while no other file of the study waits for a commit is committed by the interface, by itself.
- A part with one step shows no count of steps. The part Change names the change and counts inside it: "Part 8 of 8, change 2 of 3, step 3 of 6", and "the report after the changes, step 1 of 3" for its last steps. It shows no bar of steps: its table is its progress.
- The page of a job no longer holds the block of the study with its table and its buttons. One line says the place of the job in its part and what the study does now, and links back to the page Study, which alone has the press of a part and "Stop after this step".
- The progress of the parts Run and Reproduce lists the three finished runs that are newest. The ones before them are folded, so "Stop after this step" stays near the top of the page.
- The panel of the coach shows its last answer only while the next action of the study is the one that the answer was asked at. After that it names that action and links the page of the answer.
- The button "Explain this step" searches the documentation with the words of the next action, not with the words of its fixed question, which found the pages about the coach at every step. At the report and at a change the model is now given the sections about them.
- The form of a deviation lists the numbered clauses of the protocol record, each with its number and its title, under a first entry "choose the clause that was deviated from". No clause is chosen beforehand. A record without numbered clauses gets a field for the number.
- The page "Stopped" has no coach beside it, no link in its bar and no counter.

### Fixed
- The line "Gate stopped at: rate the survivors (stage 1)" named the stage at which the part had stopped, also after the gate had moved on. It names the action as it is now.

## [0.16.0] - 2026-12-22

### Added
- While a part runs, the page Study shows its progress: how many runs of the plan are finished, the run that runs now, the time so far, an estimate of the time that is left, one segment for each run with a sign for accepted, rejected, running and waiting, and the finished runs with their times, the newest first.
- A served gate or coding page links every file of the project that it names to VS Code, at the line that the page gives, and one line opens the project directory. The links are added when the page is served. No file below a directory named `sealed` is linked, and the data, the style and the script of the page are served byte for byte.
- The part Change says which question it answers and shows a table with one row for each change of the plan: the files of its patch, the expected and the named stale units, and the verdict of each rebuild.
- A finished study lists what is left to do, and the button "Stop the interface" stops the server as Ctrl-C does (`POST /stop`). The button is refused while a step runs.
- The preview of the freeze says that the paths of "The files of the commit" are relative to the project, and names the project directory.
- The decision record `study-pages-support-the-person`, the unit record `ui.progress`, and the intent items UIRTE-13 and UIPRS-3.

### Changed
- The coach shows its answer formatted: bold, italic, code, lists and headings of the answer are rendered, and every piece of the text is escaped. A long answer scrolls inside the panel.
- The block of a running part says "Nothing needs to be pressed" and explains what "Stop after this step" does.
- A review page is no longer served byte for byte as a whole: the markup above its data block carries the links to the editor.
- The package requires babregen 0.35.0 or newer, and the two tutorials name babregen 0.35.0, babregen-slm 0.16.0 and the tag `babregen-v0.35.0` of the examples.
- The gate pages, the coding pages and the report are those of babregen 0.35.0: a rating can be changed until the answers of its stage are submitted, the gate page shows the change in the lines of the file and where the line is reached from, and the report opens with what needs a decision and lists the regenerated modules.

### Fixed
- Change checks each patch against the tagged freeze of the active protocol. If the freeze cannot be verified or the patch was added or changed later, the page leaves the change to the user.
- A failed commit verification now leaves the commit, index and working tree intact. If Git refuses the commit, Change checks the rollback and reports any failure.

## [0.15.0] - 2026-12-20

### Added
- The part Change makes a change that the project holds as a patch, `templates/study/changes/<name>.patch`, where the name is the one of the entry `[[plan.changes]]`. The press applies the patch, commits the files that it names and nothing else, and goes on with `babregen stale`, the regenerations and the commit of the folder. It goes on with every later change that has a patch, so the three changes of mathregen and the report after them need one press and no terminal. The page shows the patch, folded, before the press.
- A patch is not applied if it is not committed, differs from its committed state, cannot be read, moves or copies a file, names a file in the study directory, below `templates/` or outside the project, or does not apply to the files as they are. The page says why in one sentence, and the change is then the person's, as before. A commit that fails takes the patch back.
- `babregen-slm start --example` takes the newest state of the examples for the installed babregen: the tag `babregen-v<version>-<n>` with the highest number, and `babregen-v<version>` if the examples have none or cannot be asked. For babregen 0.34.0 this is `babregen-v0.34.0-1`, which holds the three patches of mathregen.
- The decision record `change-from-template` and the intent item UICHG-8 of the unit `ui.changes`. The record narrows `change-part`: the interface writes into the records what a committed patch of the project says, and no text of its own.

### Changed
- A project without patches is as before: a change is made and committed in a terminal.
- The two tutorials name babregen-slm 0.15.0 and the tag `babregen-v0.34.0-1` of the examples. The walk of the part Change with the patches and a model is not on record yet: the tutorial says what was checked.

## [0.14.3] - 2026-12-20

### Changed
- The two tutorials name the current releases. They are for babregen 0.34.0 and babregen-slm 0.14.3, clone the examples at the tag `babregen-v0.34.0`, and their checks of the installed sources compare with the tags `v0.34.0` and `v0.14.3`.
- The coach answers from the pages of babregen 0.34.0, in which a slow unit that depends on a faster one is a warning (`PACE04`) and no longer an error (`src/babregen_slm/data/corpus.json`).
- The test suite passes with babregen 0.34.0. The lower bound stays babregen 0.31.0, because the package calls nothing that is newer.

## [0.14.2] - 2026-12-20

### Added
- A section "How to cite" in `README.md`, which the repository and PyPI show, and a page "How to cite" of the site (`docs/cite.qmd`). Both give the article arXiv:2610.17197 and its entry for BibTeX. The entry is the file `CITATION.bib`, which the page includes and offers for download. `CITATION.cff` holds the same reference in the Citation File Format, and the project URLs name the article as "Citation". A test keeps the four places the same (`tests/test_citation.py`).

### Changed
- The two tutorials name the current releases. They are for babregen 0.33.1 and babregen-slm 0.14.2, clone the examples at the tag `babregen-v0.33.1`, and their start scripts check the checkouts against `v0.33.1` and `v0.14.2`. The pages were not walked again.
- The coach answers from the pages of babregen 0.33.1, which hold the JSON documents of a gate and a coding and the sections "How to cite" of both packages (`src/babregen_slm/data/corpus.json`).
- The test suite passes with babregen 0.33.1. The lower bound stays babregen 0.31.0, because the package calls nothing that is newer.

## [0.14.1] - 2026-12-19

### Fixed
- Three texts told a person to promote or dismiss an observation "in the record": the last line of `babregen-slm live --write`, the head of the step "Add an observation", and the section "live" of the reference page. babregen 0.32.0 reports a record that was settled by hand without the key `settled` as `PROV16`. The texts now name the commands `babregen observe promote` and `babregen observe dismiss` of babregen 0.32.0.

### Changed
- The two tutorials name the current releases. They are for babregen 0.32.0 and babregen-slm 0.14.1, clone the examples at the tag `babregen-v0.32.0`, and their start scripts check the checkouts against `v0.32.0` and `v0.14.1`. The pages were not walked again.
- The coach answers from the pages of babregen 0.32.0, which hold the command `babregen observe` (`src/babregen_slm/data/corpus.json`).
- The test suite passes with babregen 0.32.0. The lower bound stays babregen 0.31.0, because the package calls nothing that is newer.

## [0.14.0] - 2026-12-19

### Added
- The command `babregen-slm live TRACES` reads the spans that a consumer of the project recorded with OpenTelemetry, as a file of OTLP JSON Lines (`babregen_slm.live`). A span belongs to a unit when its attribute `code.function.name` is a public name of that unit. Spans that ended with an exception and agree in the unit, the function and the type of the exception are one signal. The local model is asked which intent item a signal is about and whether the observation conforms to it or violates it. Its reply is read against the ids of the unit and three words. With `--write` babregen writes an evidence record for a signal that an intent item does not promise. The statement of a record is built by the command, and the model writes no word of it. The command needs no package of OpenTelemetry.
- The options of `live`: `--messages` keeps the message of the first exception, `--values` keeps the other attributes of the spans and reads the spans that returned, `--unstated` writes a signal for which the model names no intent item as an evidence record without one, and `--model NAME` names the model.
- The reference page has the section "live". It states what a study on two units of mathregen measured (ADR 0003 of babregen): without `--values` the command fails, with `--values` the model named the right intent item for 9 of 10 faults with an exception, and the durable evaluations found 9 of 9 of the same faults without a model.

### Changed
- babregen-slm needs babregen 0.31.0 or newer (`pyproject.toml`). `preflight.MINIMUM_BABREGEN` is 0.31.0, and `preflight.require_babregen` refuses a babregen whose evidence records need an intent item.
- The two tutorials name the current releases. They are for babregen 0.31.0 and babregen-slm 0.14.0 and clone the examples at the tag `babregen-v0.31.0`.
- The coach answers from the pages of babregen 0.31.0 (`src/babregen_slm/data/corpus.json`).

### Not in this release
- `--unstated` was not part of the study. No share of right and wrong records is known for it.
- The command `live` has no unit record and no step in the interface.

## [0.13.0] - 2026-12-18

### Added
- The part Change, the eighth part of the page "Study". It exists if the plan names changes after the runs (`[[plan.changes]]` of `regen/ui.toml`, babregen 0.29.0). A change is made and committed by a person. One press then stores the output of `babregen stale --order --format json` as `<study>/change/<name>/stale.json`, regenerates every unit that the file names once with the first seed of the plan, commits the folder of the change with the message `study: change <name>, what was stale and the regenerated units`, and pushes. After the last change the same press writes the report again, commits it and pushes (`ui.changes`, `ui.parts`, `ui.state`, `ui.routes`).
- The page offers the press only after a commit follows the last commit of the report or of a change, and while no file outside the study directory is new or changed without a commit. Until then it names the change, the units that the plan expects, and the files that wait.
- An aborted regeneration stops the part with a block "Stop". It goes on once a deviation names the run directory. A run directory without a record stops it until a person removes the directory.
- The decision record `change-part` and the unit record `regen/units/ui.changes.toml` with five intent items and their evaluations (`tests/test_regen_eval_ui_changes.py`).
- The page "A study of your own project" has the section "The changes after the runs", and the tutorial on mathregen has the section "Change".

### Changed
- babregen-slm needs babregen 0.29.0 or newer (`pyproject.toml`). `preflight.MINIMUM_BABREGEN` is 0.29.0, and `preflight.require_babregen` refuses a babregen without `Change` in `babregen.studyplan`.
- A study whose plan names changes is no longer finished after the part Report. A plan without changes is finished there as before, and the list of the parts shows "Change: not needed".
- The pages count eight parts: a running part reads "Part 2 of 8".
- A file below `<study>/change/` is no file of the machine part. It does not count for the commit of the part Reproduce and brings no stage back (`ui.changes.machine_changes`).
- The two tutorials name the current releases. They are for babregen 0.29.0 and babregen-slm 0.13.0 and clone the examples at the tag `babregen-v0.29.0`. Their paragraphs on the report describe the order of babregen 0.29.0: the summary first, then the recommendations, one section for each research question, the archive and the appendix.
- The coach answers from the pages of babregen 0.29.0 (`src/babregen_slm/data/corpus.json`).

### Fixed
- The commit of a report that was written again failed if a chart did not change, or if the new report no longer drew a chart of the old one: the commit named files that it did not hold. The commit of a report now takes the report files that differ from HEAD, with the removal of a chart (`ui.changes.report_changes`). The part Report uses the same rule.

### Removed
- `ui.guide.changed_files`. The state of the study counts the files of the machine part with `ui.changes.machine_changes`.
- `ui.state.report_files`.

### Not in this release
- The interface does not make a change. It writes no record of the project.
- The tests of the part Change use fixture studies, and a script stands in the place of `babregen run` in the one test that presses through a regeneration. The three changes of the example study were walked once with the model Qwen4-35B-A3B, on 2026-12-18, on a copy of the mathregen study of that day: a script made the three commits and pressed the part, and no person clicked in a browser. `babregen stale` named the same units and nodes as in the archive of that study, the three regenerated candidates were accepted, and the report read "3 of 3". That study was made with babregen 0.28.1, so the version rule of its gate was switched off for this walk.
- A study uses one version of babregen. If the gate of a study was built by another version, the page leads to the gate and not to the part Change, as before this release.
- The pictures of the tutorial on spanregen are those of 2026-12-17 and show seven parts.

## [0.12.1] - 2026-12-18

### Fixed
- The block "Next: approve the agents" on the result page of the freeze did not look like a stop, and the link "Back to the study" below it invited to go on in the browser. The block is now a warning with a red border. It opens with "Warning: leave the browser now", lists the four steps with the directory of the project, and says that Prepare, Calibrate, Run and Reproduce need no agent while the Gate and the Coding do not start without the approval (`ui.freeze_pages`, `ui.html`).

### Not in this release
- The approval is still asked on the terminal only. The standing notice on the other pages is unchanged.

## [0.12.0] - 2026-12-18

### Added
- The command `babregen-slm suggest UNIT [--count N] [--write] [--mock-model]`. It asks the model of the plan, on this machine, for intent items of one unit. The model is sent the source of the module and the invariants that the unit has, and no evaluation file and no file of a study. Without `--write` the suggestions are printed. With `--write` babregen writes each as a suggestion record below `regen/suggestions/` (`babregen.write.add_suggestion`), which is no part of the regeneration bundle. The origin of a record names the model, this package with its version and a hash of the request (`suggest`, `cli`).
- The step "Suggest intent items" (`/step/suggest`), linked on the setup page. The first press shows the request and what the model is told first, and it sends nothing. The second press asks the model once, and babregen writes the suggestion records (`ui.steps`).
- The step "Add an intent item" has the field "Suggestion to accept". It accepts one suggestion record through `babregen add intent` with a suggestion. A field that is left empty takes the suggested text, a field that is filled replaces it, and the record is marked as accepted. No step accepts several suggestions.
- The decision record `suggestions-by-the-model`. It replaces the rule of release 0.3.0 for intent items: the model may suggest, babregen writes, and a person accepts each item. The commands `draft-decision` and `suggest-evals` stay removed.
- The unit record `regen/units/suggest.toml` with three intent items and their evaluations (`tests/test_regen_eval_suggest.py`).

### Changed
- babregen-slm needs babregen 0.28.0 or newer (`pyproject.toml`). `preflight.MINIMUM_BABREGEN` is 0.28.0, and `preflight.require_babregen` refuses a babregen without `add_suggestion` in `babregen.write`. The pages and the README name this bound. Before, they named 0.20.0 while the dependency was already higher.
- The two tutorials name the current releases. They are for babregen 0.28.0 and babregen-slm 0.12.0, clone the examples at the tag `babregen-v0.28.0`, and their start scripts check the checkouts against `v0.28.0` and `v0.12.0`.
- The coach answers from the pages of babregen 0.28.0, which describe the suggestion records. The corpus is built again (`src/babregen_slm/data/corpus.json`).

### Not in this release
- The model that suggests is the model of the plan, so a project without a study plan has no model to ask.
- The suggestions were tested with fixed replies and the mock model. No test asks a real model, and the quality of the suggestions of a small model was not measured.
- A suggestion is rejected by a line in its record. The interface has no button for it.

## [0.11.0] - 2026-12-18

### Added
- The command `babregen-slm export-otel RUN [-o FILE] [--endpoint URL] [--remote]`. It turns `events.jsonl` of a run directory into one trace in the JSON encoding of the OpenTelemetry protocol (OTLP). Without an option the trace is printed, `-o` writes it as one line, and `--endpoint` posts it to a collector with OTLP over HTTP (the path `/v1/traces` is added). A collector that is not this machine is refused without `--remote`. Every event is one span, the ids are derived from the run, and the attributes carry the prefix `babregen.`. The command needs no package of OpenTelemetry, so babregen stays the one runtime dependency (new module `babregen_slm.otel`).
- The step "Add an observation" (`/step/add-evidence`), linked on the setup page. It writes an evidence record of babregen 0.27.0 below `regen/evidence/`: one observation about an intent item of a unit. The first request shows the text and writes nothing (`ui.steps`, with `babregen.write.add_evidence`).

### Changed
- babregen-slm needs babregen 0.27.0 or newer (`pyproject.toml`).
- The two tutorials name the current releases. They are for babregen 0.27.0 and babregen-slm 0.11.0, clone the examples at the tag `babregen-v0.27.0`, and their start scripts check the checkouts against `v0.27.0` and `v0.11.0`.
- The coach answers from the pages of babregen 0.27.0, which describe the evidence records. The corpus is built again (`src/babregen_slm/data/corpus.json`).

### Not in this release
- The export was checked against the published encoding and with a local HTTP server that stands in for a collector. It was not opened in a trace viewer.
- A part in which the model drafts intent items is not built. Release 0.3.0 removed the draft commands on purpose, and the maintainer decides whether they come back.

## [0.10.0] - 2026-12-18

### Changed
- babregen-slm needs babregen 0.26.0 or newer (`pyproject.toml`). That release removed twelve command names, so babregen-slm 0.9.0 does not work with it.
- Four steps have the name of the command of babregen 0.26.0, and so have their addresses: `/step/run` (was `/step/local`), `/step/unit` (was `/step/new-unit`), `/step/add-decision` (was `/step/new-decision`) and `/step/help` (was `/step/explain`). A regeneration starts `babregen run`. The kind of a job in the job list follows the step (`ui.steps`, `ui.parts`, `ui.routes`).
- The command lines and the texts that the interface shows use the commands of babregen 0.26.0: `babregen run`, `babregen unit`, `babregen add decision|intent|consumer|deviation`, `babregen help`, `babregen check --compact|--measures` and `babregen why --bundle`.
- A project without an architecture record is told to run `babregen init`, which drafts the file from the source tree (`ui.web`).
- The two tutorials name the current releases. They are for babregen 0.26.0 and babregen-slm 0.10.0, clone the examples at the tag `babregen-v0.26.0`, and their start scripts check the checkouts against `v0.26.0` and `v0.10.0`.
- The coach answers from the pages of babregen 0.26.0. The corpus is built again (`src/babregen_slm/data/corpus.json`).

## [0.9.0] - 2026-12-18

### Added
- The step "Timeline of a run" (`/step/trace`), linked on the setup page. It shows the steps of one run as a tree, each with its seconds, its status and its attributes: the attempts, the sessions with the model and the calls of pytest. A second table lists the ten slowest tests. The steps are read from `events.jsonl` of the run directory, which babregen writes from 0.25.0 on (`ui.steps`, with `babregen.events`).

### Changed
- babregen-slm needs babregen 0.25.0 or newer (`pyproject.toml`).
- The two tutorials name the current releases. They are for babregen 0.25.0 and babregen-slm 0.9.0, clone the examples at the tag `babregen-v0.25.0`, and their start scripts check the checkouts against `v0.25.0` and `v0.9.0`.
- The coach answers from the pages of babregen 0.25.0, which describe the command `trace` and the event file. The corpus is built again (`src/babregen_slm/data/corpus.json`).

## [0.8.0] - 2026-12-18

### Added
- Two steps for the record graph of babregen 0.24.0, linked on the setup page. "Nodes of a bundle" (`/step/why`) lists the nodes behind the bundle of a unit, each with the start of its hash, and marks the nodes that differ from those that the newest run of the unit recorded. "Stale units" (`/step/stale`) lists the units whose records, contracts or module changed since their newest run, with the nodes that differ, in the order in which to regenerate them (`ui.steps`, with `babregen.graph`).

### Changed
- babregen-slm needs babregen 0.24.0 or newer (`pyproject.toml`).
- The two tutorials name the current releases. They are for babregen 0.24.0 and babregen-slm 0.8.0, clone the examples at the tag `babregen-v0.24.0`, and their start scripts check the checkouts against `v0.24.0` and `v0.8.0`.
- The coach answers from the pages of babregen 0.24.0, which describe the commands `graph`, `why` and `stale` and name `babregen-slm start`. The corpus is built again (`src/babregen_slm/data/corpus.json`).

## [0.7.6] - 2026-12-17

### Changed
- The two tutorials name the current releases. They are for babregen 0.23.0 and babregen-slm 0.7.6, clone the examples at the tag `babregen-v0.23.0`, and their start scripts check the checkouts against `v0.23.0` and `v0.7.6`. The spanregen page says that `babregen coding report` prints the answers beside the proposals since babregen 0.23.0 (`docs/tutorial-spanregen.qmd`, `docs/tutorial.qmd`, `docs/getting-started.qmd`, `README.md`).
- The coach answers from the pages of babregen 0.23.0. The corpus is built again (`src/babregen_slm/data/corpus.json`).

## [0.7.5] - 2026-12-17

### Changed
- The two tutorials name the current releases. They are for babregen 0.22.1 and babregen-slm 0.7.5, clone the examples at the tag `babregen-v0.22.1`, and their start scripts check the checkouts against `v0.22.1` and `v0.7.5` (`docs/tutorial-spanregen.qmd`, `docs/tutorial.qmd`, `docs/getting-started.qmd`, `README.md`).
- The coach answers from the pages of babregen 0.22.1. They no longer say that `babregen coding report` prints the answers beside the proposal of the model: that comparison is printed by `babregen coding intake` after the final answers are taken in. The corpus is built again (`src/babregen_slm/data/corpus.json`).

## [0.7.4] - 2026-12-17

### Changed
- The two tutorials name the current releases. They are for babregen 0.22.0 and babregen-slm 0.7.4, clone the examples at the tag `babregen-v0.22.0`, and their start scripts check the checkouts against `v0.22.0` and `v0.7.4`. The spanregen page says that the section "Coding of the rejected runs" of the report shows the own answer, the revision and the seconds since babregen 0.22.0. The page was not walked again: its counts, times and pictures stay those of the walk of 2026-12-17 with babregen 0.20.0 (`docs/tutorial-spanregen.qmd`, `docs/tutorial.qmd`, `docs/getting-started.qmd`, `README.md`).
- The coach answers from the pages of babregen 0.22.0. The corpus is built again from them and from the pages of this release (`src/babregen_slm/data/corpus.json`).

## [0.7.3] - 2026-12-17

### Changed
- The two tutorials name the current releases. They are for babregen 0.21.0 and babregen-slm 0.7.3, clone the examples at the tag `babregen-v0.21.0`, and their start scripts check the checkouts against `v0.21.0` and `v0.7.3`. The spanregen page describes the coding pages of babregen 0.21.0: marks for each evaluation of each attempt, one row for every evaluation that failed, the change of the last repair, and the own answer beside the proposal. The page was not walked again: its counts, times and pictures stay those of the walk of 2026-12-17 with babregen 0.20.0, and the pictures of the coding pages show the layout of that release (`docs/tutorial-spanregen.qmd`, `docs/tutorial.qmd`, `docs/getting-started.qmd`, `README.md`).
- The coach answers from the pages of babregen 0.21.0. The corpus is built again from them and from the pages of this release (`src/babregen_slm/data/corpus.json`).

## [0.7.2] - 2026-12-17

### Changed
- The block "The decision text that you approve" of the freeze on the setup page shows the text for reading, through the new module `babregen_slm.ui.prose`. The clauses `(1)` to `(n)` are a list with the label of each clause in bold, paragraphs are separated by blank lines, and `**bold**`, `*italic*` and backtick spans are rendered. Everything is escaped first, so no tag, link or attribute of the text reaches the page, and a mention such as "clause (6)" inside a sentence does not start a clause. One sentence below the text says that the page formats it. The block "The record as babregen writes it" keeps the raw text in a `<pre>` (`src/babregen_slm/ui/prose.py`, `src/babregen_slm/ui/freeze_pages.py`, `src/babregen_slm/ui/html.py`, `regen/units/ui.prose.toml`, `tests/test_regen_eval_ui_prose.py`, `tests/freeze_project.py`).
- A bold or italic span of that text is at most 400 characters long, so a text of many marks costs no quadratic time.
- The spanregen tutorial was walked again from an empty directory on 2026-12-17 with babregen 0.20.0 and babregen-slm 0.7.1. Its counts and times are those of that walk: 17 of 21 runs accepted, three surviving mutants, four rejected runs coded as ambiguous knowledge, every hash of the archive in agreement, no deviation, and 79 minutes from the first press to the report (`docs/tutorial-spanregen.qmd`).
- The spanregen tutorial has a new section "The walk in pictures" with an animated picture of 21 states of the interface. The name of the person and the home directory are replaced in the pictures, and no picture shows a proposal of the model (`docs/walkthrough-spanregen.webp`, `docs/tutorial-spanregen.qmd`).
- The spanregen tutorial says that the terminal asks for no approval if the machine holds the approvals of an earlier walk in the same directory (`docs/tutorial-spanregen.qmd`).
- The two tutorials name the current release of this package. Their start scripts check the checkout against `v0.7.2`, and the spanregen page says that its walk was done with babregen-slm 0.7.1 (`docs/tutorial.qmd`, `docs/tutorial-spanregen.qmd`).

## [0.7.1] - 2026-12-16

### Changed
- The package needs babregen 0.20.0 or newer (`babregen>=0.20.0`), and `preflight.MINIMUM_BABREGEN` is 0.20.0. This is a breaking change for the babregen that is needed. The report of a study has eleven sections since that release. The new section "Integrity of the archive" recomputes the SHA-256 of the archived bundle, of the kept module of each attempt, and of the final candidate, compares the hashes of the inputs and of the scoring environment across the records, and gives the order of the stages in time. The section "Deviations" compares the completed runs with the plan of `regen/ui.toml`, so a repetition that the plan names is no deviation. `preflight.require_babregen` refuses a babregen whose `babregen.studyfacts` has no `read_deviations`. The text of the step "Report", the two tutorials, and the pages on the installation say so (`pyproject.toml`, `src/babregen_slm/preflight.py`, `src/babregen_slm/ui/steps.py`, `docs/architecture.qmd`, `docs/tutorial.qmd`, `docs/tutorial-spanregen.qmd`, `tests/test_preflight.py`, `tests/test_cli.py`, `tests/test_start.py`).
- The coach answers from the pages of babregen 0.20.0, which describe the eleven sections of the report. The corpus is built again from them and from the pages of this release (`src/babregen_slm/data/corpus.json`).
- The two tutorials name the current releases. They are for babregen 0.20.0 and babregen-slm 0.7.1, clone the examples at the tag `babregen-v0.20.0`, and their start scripts check the checkouts against `v0.20.0` and `v0.7.1`. The spanregen page was not walked again: its commands were checked up to the setup page with babregen 0.18.0 and babregen-slm 0.6.3, and its counts and times stay those of the walk with babregen 0.16.0 and babregen-slm 0.5.1 (`docs/tutorial-spanregen.qmd`, `docs/tutorial.qmd`, `docs/getting-started.qmd`, `README.md`).

## [0.7.0] - 2026-12-16

### Added
- Every step of the seven parts carries the command that it runs, as words with named places such as `{study}`, in `babregen_slm.ui.parts` (`Step`, `PARTS`). `parts.table()` returns one row for every step with the part, the step, its title, its kind and the command, so that an article can print the table while it renders and the table cannot drift from the interface. The steps `rescore`, `gate prepare` and `report` build their argument lists from these words. For every other step that runs a subprocess a test builds the real argument list and compares it with the words. A step that no subprocess runs says so in its description (`src/babregen_slm/ui/parts.py`, `src/babregen_slm/ui/steps.py`, `tests/test_regen_eval_ui_parts_commands.py`).

### Changed
- The package needs babregen 0.19.0 or newer (`babregen>=0.19.0`), and `preflight.MINIMUM_BABREGEN` is 0.19.0. This is a breaking change for the babregen that is needed. The report of a study that the part "Report" writes states the four research questions since that release, and its section "Drafts of the unit records" compares a new draft of every unit record with the record of the base commit. `preflight.require_babregen` refuses a babregen without the module `babregen.redraft`. The text of the step "Report", the two tutorials, and the pages on the installation say so (`pyproject.toml`, `src/babregen_slm/preflight.py`, `src/babregen_slm/ui/steps.py`, `docs/tutorial.qmd`, `docs/tutorial-spanregen.qmd`, `tests/test_preflight.py`).
- The coach answers from the pages of babregen 0.19.0, which describe the command `redraft`, the research questions of a study, and the ten sections of its report. The corpus is built again from them and from the pages of this release (`src/babregen_slm/data/corpus.json`).
- The two tutorials name the current releases. They are for babregen 0.19.0 and babregen-slm 0.7.0, clone the examples at the tag `babregen-v0.19.0`, and their start scripts check the checkouts against `v0.19.0` and `v0.7.0`. The spanregen page was not walked again: its commands were checked up to the setup page with babregen 0.18.0 and babregen-slm 0.6.3, and its counts and times stay those of the walk with babregen 0.16.0 and babregen-slm 0.5.1 (`docs/tutorial-spanregen.qmd`, `docs/tutorial.qmd`, `docs/getting-started.qmd`, `README.md`).
- `Part.steps` holds `Step` objects in the place of pairs of key and title. `Part.keys` and `Part.title_of` give the two lists that the pages read.
- The type checker ty reports no finding in `src/` any more: precise annotations (`Outcome.next` holds read-only mappings; the signal handlers, the argument parsers and the generators have their types) and checks in the place of silenced lines. `make lint` prints the number of ty findings, and `STRICT=1` makes it block (`Makefile`, `src/babregen_slm`).

## [0.6.3] - 2026-12-16

### Changed
- The coach answers from the pages of babregen 0.18.0. The corpus is built again from them and from the pages of this release. They describe the time limit of a git call (60 seconds, and 600 for the checkout of the scoring worktree), and their tutorials clone the examples at `babregen-v0.18.0` (`src/babregen_slm/data/corpus.json`).
- The two tutorials name the current releases. They are for babregen 0.18.0 and babregen-slm 0.6.3, clone the examples at the tag `babregen-v0.18.0`, and their start scripts check the checkouts against `v0.18.0` and `v0.6.3`. The spanregen page was walked with these releases from an empty directory up to the setup page on 2026-12-16. Its counts and times stay those of the walk with babregen 0.16.0 and babregen-slm 0.5.1 (`docs/tutorial-spanregen.qmd`, `docs/tutorial.qmd`, `docs/getting-started.qmd`, `README.md`).

## [0.6.2] - 2026-12-16

### Added
- `make publish` uploads `dist/` to PyPI with twine and the token of the section `[babregen-slm]` of `~/.pypirc`. Before the upload it refuses files of another version in `dist/`, a version without its tag, a `src/` or `pyproject.toml` that differs from the tag, and a version that PyPI already has. `make publish DRY_RUN=1` runs the checks and uploads nothing (`Makefile`).

### Changed
- The coach answers from the pages of the current releases. The corpus is built again from the pages of babregen 0.17.1, whose tutorials clone the examples at `babregen-v0.17.1`, and from the pages of this release. The corpus of 0.6.1 held the pages of babregen 0.17.0 and tutorials that named babregen-slm 0.6.0 (`src/babregen_slm/data/corpus.json`).
- The two tutorials name the current releases. They are for babregen 0.17.1 and babregen-slm 0.6.2, clone the examples at the tag `babregen-v0.17.1`, and their start scripts check the checkouts against `v0.17.1` and `v0.6.2`. The spanregen page was walked with these releases from an empty directory up to the setup page on 2026-12-16. Its counts and times stay those of the walk with babregen 0.16.0 and babregen-slm 0.5.1 (`docs/tutorial-spanregen.qmd`, `docs/tutorial.qmd`, `docs/getting-started.qmd`, `README.md`).
- `docs/releasing.qmd` names `make publish` for the upload of a release.

## [0.6.1] - 2026-12-16

### Fixed
- The result page of a run shows the skipped counts. The rule `accept/2` of babregen 0.17.0 rejects a run in which an evaluation was skipped, and such a run appeared as rejected with no failure and no error. The table "Attempts" has the column `skipped`, and the table "Final module" the column `unit_tests_skipped`. A run record of an older release has no such count, and its cell is empty (`ui/results.py`).

### Changed
- The two tutorials name the current releases. "Tutorial: a study on spanregen, from zero" installs babregen-slm 0.6.0 from PyPI into an environment of its own, clones the examples at the tag `babregen-v0.17.0`, and starts the interface from that environment. Its counts and times stay those of the walk with babregen 0.16.0 and babregen-slm 0.5.1, and the page says so. The start scripts of both tutorials check the checkouts against `v0.17.0` and `v0.6.0` (`docs/tutorial-spanregen.qmd`, `docs/tutorial.qmd`, `docs/getting-started.qmd`, `README.md`).

## [0.6.0] - 2026-12-15

### Added
- The page "Tutorial: a study on spanregen, from zero" (`docs/tutorial-spanregen.qmd`) walks a whole study on the example project `spanregen`, whose four units build on each other, from an empty directory to the report. It names every command and every press, the counts and the times of a walk of 2026-12-15, and a table of what can go wrong. The examples are cloned at the tag `babregen-v0.16.0-spanregen`.

### Fixed
- Two messages of `babregen-slm start --example` named the command `babregen-slm start --root DIR`, which the parser refuses. They name `babregen-slm --root DIR start`: the option stands before the command (`start._example`).

### Changed
- The package goes to PyPI. The classifier `Private :: Do Not Upload` is removed, the repository is public, and the pages install the package with `uv pip install babregen-slm` (`README.md`, `index.qmd`, `docs/getting-started.qmd`, `docs/study.qmd`, `docs/tutorial.qmd`). `docs/releasing.qmd` describes a release on PyPI. The link to the issues is removed from `[project.urls]`.

## [0.5.1] - 2026-12-14

### Fixed
- The heading of the block of the freeze names the press that it offers: "Next: Create the branch study", "Next: Hash the model file", or "Next: Freeze the study". A line below it names the steps of the freeze in their order (`freeze_pages.STEPS`, `freeze_pages._wrap`). The anchor `#freeze` and the links to it stay.
- The git commands that write, commit, tag, and push run with `LC_ALL=C` and `LANGUAGE=C`, so a failed push says its reason in English on a machine with another language (`commit._env`, the one environment of `commit._git`). The rest of the environment stays. The read-only git calls of babregen (`babregen._git.run`) keep the language of the machine.
- The table "What the interface found" has the row "agents" if the project has a `regen/agents.toml` with a command. It names the commands by their roles and says `ok` with "approved", or `missing` with the sentence that tells to stop the interface and approve on the terminal (`detected._agents`). It shows no command and writes no approval.
- The bar reads "waits for the commit of Reproduce: N" while every file that is not committed is a file of the machine part of the study, and "not committed: N" for everything else (`web.not_committed`, with `studyfacts.study_changes`).

### Changed
- The tutorial says to load the model before the start and shows two scripts that start a study from the source checkouts of babregen and babregen-slm (`#sec-tut-source`). The tutorial lists the `lms` commands that check, load, and serve the model. Getting started points to the model step and the scripts. The start page names babregen 0.16.0.

## [0.5.0] - 2026-12-14

### Fixed
- The finished study opens its HTML report in the browser. `routes.report_page` serves `GET /study/report.html`: the file `REPORT.html` of the configured study, byte for byte, only if it is a regular file below the project that is committed and unchanged against HEAD (a 409 page says why otherwise, a 404 page says that there is none). The route has a policy of its own, `review_pages.report_policy`: `default-src 'none'` and the style block by its SHA-256 hash, nothing else. The block "Done: the study is finished" has this link first, in a tab of its own, and the editor links for `REPORT.md` and the figures below it.
- The table "Files written" shows a listed file that is gone and that HEAD does not hold as `removed` (neutral), where it said `untracked` for the `.gitignore` that babregen removes after the last stage of a gate. A commit that takes in files below `sealed/` says how many in its result (`commit.run_plan`), with no name and no content.
- Without a remote the sentence before a rating page says that nothing is pushed and that the project has no remote, and promises no option to publish (`commit.Repository.remotes`).
- The button of the page "Study" at a built rating page opens the rating page in a tab of its own, at the address of the button of the directory page. The directory page stays reachable by the link "the page of the directory". `guide.Action` has the field `new_tab`.
- The text of "Continue: Gate" and "Continue: Coding" says what the press does next (`parts.Part.goes_on`, `parts.sentence(index, key)`, `reviews.stage_words`), not the text of the whole part. After an aborted run the text of "Continue: Run" says that the press runs the seed again as a new attempt and then the runs that are left, and that the aborted attempt stays in the records and is counted as aborted. A step that ended with the summary `aborted: network` reads "ended aborted (network)" and not "ended failed (aborted: network)".
- The sentence on the files below `sealed/` that a commit took in names their count once.
- After a submit the page no longer repeats "stopped at" for the action that the person has just done. A failed step is still said until a new press ends.
- With several remotes the sentence before a rating page no longer promises an option to publish, which the result cannot offer there.
- The file `stderr.log` of pi fills while pi runs (`read1` in the reader of the standard error). It was filled only at a full block of 64 KiB or at the end of pi, so two tests that waited for a line of the fake pi waited in vain, and one of them failed on a loaded machine.
- Counts of one use the singular: "1 rating", "1 run", "1 survivor", "1 file". One helper, `html.counted`, replaces `status._some` and `state._plural`.

### Changed
- The served rating page arrives with the name of the person filled in. `review_pages.page_work` builds a gate page and a coding page with `rater` set to the name of the row "person" of the setup page (`git config user.name`, none if it is empty). The serve check `review_pages._verified` compares the page file with the rebuild after `strip_rater` took the name out, so a page that differs in anything else is still refused. The hash of the page is the same with and without a name. This is a breaking change for the babregen that is needed: `babregen>=0.16.0`, and `preflight.require_babregen` refuses a babregen whose `babregen.review.page` has no `strip_rater`. `preflight.MINIMUM_BABREGEN` is 0.16.0. The setup row "babregen" only shows this number as the first supported version and compares no numbers.
- The result pages of the freeze and of a rating submit (`kind review-submit`) no longer push toward publishing. Their lead is the next action of the study, the same block as on the page "Study" (one `state.study_state` for each request), with its one filled control, or the approval of the agents on the terminal while one waits, which has no control. Publishing is a quiet block below it, "Optional: publish the branch" (with an upstream, "Optional: push the branch and the tag" for the freeze), with an outline button that is never filled. It says that nothing waits for it and that the later commits of the parts are pushed too once the branch is published. The guards stay: the push is never forced, and the remote is asked whether the name is free. This is a breaking change for callers: `freeze_pages.push_lead` is `freeze_pages.push_option` and returns the quiet block, `commit.publish_option` is new, and `routes.FIRST_PUSH` is gone.
- The sentences "The button publishes the branch: it is the next action. The study goes on when the commit is on the remote." and the same for the upstream ("Press Push: it is the next action. The study goes on when the commit is on the upstream.") are removed from the sources, the units, and the docs: they were false. The study goes on without an upstream, and every part says "does not push because ... has no upstream". The sentence before a rating page says that the result offers to publish the branch, as an option that nothing waits for.
- Setup page, row "project": a detached head, the state of a clone at a tag, has the state `by the freeze` and the sentence that the freeze below creates the branch `study`. The red state `missing` stays for a head that the freeze cannot mend.
- The table "Files written" of a job page shows a file that git ignores as `ignored`, in the neutral style, with the note "not meant for a commit" (`web.shown_states`, `git check-ignore` with an argument list and `--`). `untracked` stays for a file that is new and not ignored.

### Fixed
- A finished study offered the last part again. With every part done, the page "Study" and the setup page still showed "Next: Report" with a filled button, and a press wrote the report again. `routes._kind` knew no finished study, so the state "done" of the guide was taken for the press of the part Report. The lead of a finished study is now "Done: the study is finished". It names `regen/runs/<study>/REPORT.md` and the commit that holds it, links `REPORT.md`, `REPORT.html`, and the figures, and has no filled control. A branch without an upstream gets one quiet sentence that the study is not published. A press of the part on a finished study is refused with 409 and one sentence, and nothing is written (`routes._finished_lead`, `routes.post_part`).

## [0.4.0] - 2026-12-13

### Added
- The coach can propose changes through pi, an optional external coding agent (`babregen_slm.pi`, `babregen_slm.proposal`, `babregen_slm.ui.pi_pages`). The page "Coach" has the section "Let the coach propose changes". It is shown only if the system has `/usr/bin/sandbox-exec`, `pi` is on the `PATH`, the plan names a model whose id matches `[A-Za-z0-9._:-]+`, and the model server is on this machine. Proposals through pi need the sandbox of macOS for now. Where there is none, the section says so and offers nothing, and no flag or environment variable starts pi without the sandbox. `sandbox-exec` is deprecated by Apple. The sandbox was tested with stand-ins for pi (the fake pi and small probe programs), never with pi. pi runs as `sandbox-exec -p <profile> pi ...`. One function (`pi.profile`) builds the profile: no write except to the four directories of pi below the state directory and two devices, no reading of the data of the clone, of its top directory and of its git directory, no access to the directory of the approvals of agents, and no network except the port of the model server. The start line is built by one function: `--tools read,write,edit`, no extensions, MCP servers, skills, prompt templates, context files, trust of project files, session file or network. A model id or path that begins with a dash is refused. One function writes to the input of pi and accepts `prompt` and `abort` only. pi works in a plain copy of the project at `HEAD` below the state directory (`<git dir>/babregen-ui/<key>/pi/worktree`), written from the objects of the commit with no checkout, so no attribute, filter or hook applies. No git command runs in the copy. A file or directory named `.git` in any spelling stops the session. The agent directory, the home and the temporary directory of pi are made new for every turn. pi does not run while a gate or a coding is blinded, while a step or a chain runs, or while the records do not load. The one predicate is `Situation.step_back`. A coding is blinded until its final answers are taken in (`coach_pages.blinded_by`). pi is stopped when a step begins, a part is pressed, or the server stops, and `Session.stop` returns for every caller only when no process of pi is left. The pid of pi is in the record of the job, and a server that starts stops a pi that an earlier server left (`pi.recover`). After every turn the interface checks the tool events (as pi reads a path: `@`, `~`, `file://`, Unicode spaces), reads the copy, compares the configuration, attributes and hooks of the clone without git, and then compares `git status` and `HEAD` of the clone with the hash of every listed file. Every git call of the feature runs with `core.fsmonitor=false`, no hooks, no attributes, no external diff and a clean environment. The page shows the whole difference, made from bytes, with control and direction characters written as codes, a list of the files that steer later steps, and the button "Apply these N files to the project", which writes exactly the bytes that were hashed and commits nothing. It refuses a path below `regen/runs/` or `regen/decisions/` or whose directory resolves there or into `.git`, a `.git` component, `.gitattributes` and `.gitmodules`, a path outside the project, a symbolic link, a file above 2 MiB, more than 200 files, a text name that is not text, a target that changed in the clone since the copy was made, a state in which pi may not run, and a difference that is not the one the page showed. "Discard the proposal" removes the copy. `babregen-slm start` prints one line on whether pi and a sandbox are found and never starts pi. The residual risk is stated in `docs/coach.qmd`. The code was built and tested against a fake pi (`tests/fake_pi.py`) and follows the documentation of pi 1.10.0. The real pi was not started, so it is not known whether Node and pi run inside the profile.
- The coach answers from the documentation of both packages. A corpus of excerpts (`src/babregen_slm/data/corpus.json`, shipped as package data) is built at development time by `make corpus BABREGEN_SRC=...` (`python -m babregen_slm.corpus_build`) from `README.md`, `index.qmd` and `docs/*.qmd` of babregen-slm, `README.md`, `docs/*.qmd` and `docs/tutorials/*.qmd` of babregen, and the `--help` text of every command and subcommand of both command lines. It is cut by heading, records the versions and a SHA-256 for every source, holds no study data and no path of the machine of its author (the builder replaces such a path and reports it), and is deterministic. `babregen_slm.corpus` searches it with BM25 from the standard library (`load`, `search`). `SlmCoach.ask` builds the prompt as the rules, the situation, the excerpts with their sources and the question, within a budget of 21504 characters for a context of 8192 tokens (three characters per token, room for the answer), and cuts excerpts and never the question or the situation. The answer ends with the sources of the excerpts, from the search and not from the model. The page "Coach" shows the whole text that the model is given for "Explain this step", the page of the answer shows the excerpts, and the mock model lists them. While a gate is blinded or a step runs, no excerpt is searched. `babregen-slm ask` takes the same path. The test `test_the_corpus_is_up_to_date` compares the part of babregen-slm with its pages, and the part of babregen if `BABREGEN_SRC` is set.

### Changed
- The page "Coach", two points of a first run with pi. While the study is frozen (the tags of `freeze.record_tags`) and not finished (`StudyState.finished`), the proposal shows a notice above the list of files, and the result page of the press repeats it: "The study is frozen at the tag ... and is not finished. A commit of these files before the last run has ended is a deviation from the protocol record. Applying writes the files and commits nothing." It is a notice and no refusal, and the Apply button stays (`pi_pages.frozen_notice`, new). A waiting proposal or the notice of a turn puts the section "Let the coach propose changes" first on the page after the introduction (`pi_pages.section` returns the HTML and that fact, and so does `App.proposals`). "What the model is told" is a closed `<details>` element in every case, with the whole prompt in it.

### Fixed
- The third security review of pi, one important finding and eight smaller ones. This is a breaking change for callers: `pi.start_line` takes the arguments of the profile (`base`, `hidden`, `approvals`, `port`, `home`, `keep`) in place of the profile as text, `pi.Session.start` accepts only the new `pi.StartLine` that `start_line` returns, and `pi._check_rules` is gone.
  - The bytes that the page showed for one path could be written to another. `proposal.apply` wrote each new content to `.<name>.proposal` next to its target, so a proposal that held `x` and a new file `.x.proposal` replaced `x` with the bytes of `.x.proposal`. Every new content is now written to a file that `tempfile.mkstemp` creates with a random name that starts with `.babregen-slm-`, a name that is no path of any proposal and no file that exists. The press records a temporary name only after its creation succeeded and removes only the files that it created, so a file with a dot name next to a target survives a failed and a successful press, and a temporary file that an earlier press left does not block the next one. A proposal path whose last part starts with `.babregen-slm-` is refused.
  - `pi._check_rules` looked only for the required lines, so a profile with an appended `(allow file-write*)`, `(allow network*)`, `(allow signal)`, `(allow process-exec*)`, or `(allow file-read-data (subpath "/"))` passed. The check is gone, because no caller can pass profile text any more: `pi.start_line` writes the profile with `pi.profile` from its arguments, and `pi.Session.start` accepts only the immutable `pi.StartLine` that `start_line` made.
  - A changed file lost its permission bits: the press replaced it with a file of mode `0644` or `0755`. A changed file keeps the permission bits it has, and only the executable bits follow the mode of the proposal. No setuid, setgid, or sticky bit is set.
  - The directories of tools below which a proposal never writes now include `venv`, `env`, `site-packages`, `.mypy_cache`, `.pytest_cache`, `.ruff_cache`, `.cache`, `dist`, `build`, `.eggs`, and every `*.egg-info`, in any case. The check also covers the resolved target, so a linked directory in the clone that leads into one of them is refused. A `*.pth`, `sitecustomize*`, or `usercustomize*` file is refused and no longer only listed under the files that steer.
  - `pi_pages.post_apply` computed the notice of a frozen study after the files were written, so an exception of the study state marked the job failed although the files were applied. The notice is computed before the files are written, and `pi_pages.frozen_notice` returns an empty text on any exception.
  - `pi_pages._stored` trusted `proposal.json`. A record that cannot be read, is nested beyond the parser, is over 4 MiB, or has not the shape that `proposal.describe` makes is no proposal and is removed, so the page "Coach" stays a normal page.
  - `pi.SECRET_PLACES` gains `.zshrc`, `.zprofile`, `.zshenv`, `.bash_profile`, `.bashrc`, `.profile`, `.cache`, `.cargo`, `.pi`, `.azure`, `.oci`, `.vault-token`, `.terraform.d`, `.gem`, `.m2`, `.gradle`, `.local/share`, `Library/Mail`, `Library/Messages`, `Library/Safari`, `Library/Preferences`, `Documents`, `Desktop`, `Downloads`, and `sciebo`. A project below one of them keeps the four directories of pi open, because their rules come last, and a pi or Node installed below one of them stays readable through `keep`.
  - `pi_pages.unavailable` reports a home or a state path that the profile refuses, so the section is not offered instead of failing at the press.
  - Documented, not closed: a process that runs code inside the sandbox can read the arguments and the environment of other processes of the same user (`sysctl kern.procargs2`). Four deny rules were tried and none blocked it. The three tools of pi cannot do this. The interface passes no secret in its own arguments or environment to a child (`pi.child_env`). The text is in the module docstring of `babregen_slm.pi` and in `docs/coach.qmd` under "What no guard prevents".
- The second security review of pi, nine findings and seven smaller ones. The profile was probed with stand-in programs in `sandbox-exec`, never with pi or Node. This is a breaking change for callers: `proposal.apply` takes the worktree as its last argument, `pi.profile` takes `home` and `keep`, `pi.run_git` takes `work_tree`, `proposal.steering` takes the executable paths, and the `_text_name` rule is gone.
  - The root of the copy could be swapped for a link, because the rule that allows writing in `worktree` also covered the directory node itself. `rmdir worktree && ln -s <elsewhere> worktree` worked from inside the sandbox, and `collect` then walked the target. The profile now denies deleting, renaming, and replacing the four directories themselves (`file-write-unlink file-write-create file-write-flags`, last in the profile). `proposal.make_worktree` records the device and inode of the root next to the copy, outside the four directories. `collect`, `apply`, `remove_worktree`, and the page look at the root without following a link (`proposal.check_root`) and refuse a link, another directory, or a missing record with a `Violation`. A link is unlinked and never followed. `pi.prepare` and `pi.wipe` check the same for `agent`, `home`, and `tmp`.
  - Spotlight answered content queries about the hidden clone from inside the sandbox (`mdfind -onlyin <clone> "kMDItemTextContent == 'word'cd"`). The profile denies `com.apple.metadata*`.
  - Process control from inside the sandbox. The profile denies signals except to the process itself and its children, the pasteboard (`com.apple.pasteboard.1`), and the keychain daemons (`com.apple.SecurityServer`, `com.apple.secd`, `com.apple.securityd`). It denies the start of 35 helper programs by path (`pi.HELPER_PROGRAMS`: shells, interpreters of the system, `osascript`, `open`, `security`, `pbcopy`, `pbpaste`, `mdfind`, `curl`, `ssh`, `git`, `launchctl`, `kill`, `sudo`, and others). That list is a second line and no boundary. It denies reading the secret places of the real home (`pi.SECRET_PLACES`: `.ssh`, `.aws`, `.gnupg`, `.config`, `.netrc`, `Library/Keychains`, `Library/Cookies`, `Library/Application Support`, `.pypirc`, `.npmrc`, `.docker`, `.kube`, `.lmstudio`, the shell histories, `.gitconfig`, `.git-credentials`), except pi or Node if it lies in one of them. `(deny appleevent-send)` is not in the profile, because it had no effect on `osascript` in `sandbox-exec`. `Session.start` and `start_line` refuse a profile that lacks any of these rules or has them out of order.
  - The page showed "Binary file X changed (not shown)" when the old content was binary, although the new content was a text script that the press applied with mode 755. What is shown is decided from the new content now. New text is always shown whole. A change from binary to text is refused, and so is every file whose new content is not text ("binary files are not applied through the coach"). There is no file that is not shown and has a button. The deletion of a binary file is named and may be applied.
  - The difference prints the mode of every new or changed file whose mode is not 100644. The list marks an executable file, and the list of steering files names it. It also names `Makefile`, `makefile`, `GNUmakefile`, `justfile`, `tox.ini`, `setup.cfg`, `.envrc`, `.env*`, `*.pth`, `sitecustomize*`, `usercustomize*`, `.pre-commit-config.yaml`, `package.json`, `.gitlab-ci.yml`, `*.sh`, `Dockerfile*`, `.github/`, `.vscode/`, and `.idea/`. The press refuses a path that the clone ignores (`git check-ignore` runs in the clone with `--git-dir` and `--work-tree`, never in the copy) and a path below `.venv/`, `node_modules/`, `__pycache__/`, `.tox/`, `.nox/`, or `.direnv/`.
  - A newline in a file name forged lines of the difference through the `a/{path}` headers. A name with a control character (C0, C1, DEL), a sign of direction, a space of no width, or a space at the edge of a part is refused. Every header, list, notice, table, and log writes a name through `pi.shown_name`, which also escapes `\n`, `\r`, and `\t`.
  - `proposal.apply` works in two phases (check and write the new content next to the targets, then replace) and puts back each touched file in a try of its own, removes the directories that it made, and names what it could not put back. A file of the project that would become a directory, or the reverse, is refused before any write.
  - `pi.wipe` removes a tree through directory descriptors, so a tree 300 levels deep with long names goes, a link is never followed, and a file that cannot be removed (an immutable flag) is named and does not stop the rest.
  - A file larger than the cap is a problem without being read. Directories count toward `MAX_ENTRIES`, and `MAX_DEPTH` (64) limits the depth.
  - A request for the page "Coach" no longer walks the copy or discards anything. The proposal is made once when the turn ends and kept in `proposal.json` next to the copy (`proposal.describe`). A bad copy is discarded by the job or by a press.
  - A deeply nested JSON line from pi is an invalid line and no `RecursionError`. `pi.recover` compares resolved paths in both directions, so a state directory reached through a link is found in the command line.

## [0.3.0] - 2026-12-13

### Fixed
- Two findings of a look in a browser. Before the freeze the row "protocol record" of the setup page names the record that the freeze writes (`my-study`, from `templates/study/protocol.toml`, state "by the freeze") and no longer the older record that `regen/ui.toml` names, which the row took first when its file existed (`detected._protocol` asks for the pending freeze first). After the freeze, a notice with the number of the commands of `regen/agents.toml` that wait for an approval and `agents.RESTART_SENTENCE` stays on the result page of the push, on the setup page, and on the page Study until all are approved (`freeze_pages.approval_notice`, new). It is a note and no control: Prepare, Calibrate, Run and Reproduce stay pressable, and the Gate and Coding parts keep their refusal.
- The review of the interface (2026-12-13), fifteen findings:
  - One chain per part: `chain.press` tests and sets `App.chain` under a lock, so two simultaneous presses start one chain, and the second gets the refusal of a second press. The loop looks at "Stop after this step" at the top of every pass, also after waiting for another action, so a stop is never lost. A step that ends `ok` and leaves the state of the study as it was ends the chain as failed ("... ended without changing the study; the part stops here.") instead of running again.
  - The lead of a running chain is made from one read of `App.chain` (`routes._running_lead` takes the chain), and the Coding step reads it once: a chain that ends while a page is made is no error.
  - Shutdown: `Runner.stop` sets a closing flag and `Runner.start` refuses afterwards, so a chain thread starts no orphan process. The test suite of the setup runs through the new `Runner.run_child` in a session of its own, and `Runner.stop` terminates, waits two seconds and kills it, as it does the long job. `routes._setup_work` takes the runner.
  - A freeze whose commit was made and whose tag was not set says "The commit <sha> was made, and the tag was not set. Press again: the press sets the tag on that commit." and no longer "Nothing was committed" (`freeze._stop` decides from the head).
  - A frozen study (a tag on the commit of its protocol record) shows no form of the protocol and the study directory, and `POST /project` is refused with 409: the values are part of the freeze, and a change is a deviation. Before, nothing refused, and the form was shown again after the freeze.
  - `guide.replace_home` leaves line endings as they are, writes through a temporary file and `os.replace`, and does not follow a symbolic link; it returns the changed files and the skipped links, and the job fails and names a skipped link.
  - `git clone --branch TAG -- URL TARGET` in `babregen-slm start --example`.
  - An agent program that vanishes between the check and the start is a refusal in words (`agents.start_command`, new; `command_of` and `review_pages.prepare_agent` use it) and no longer the program "None". A value that replaces a placeholder of an agent command and begins with `-` is refused, naming the value and the placeholder (`agents.expand`).
  - Every POST, not only the submit of a review page, is refused if `Sec-Fetch-Site` is present and is not `same-origin`.
  - The parts are found by name (`parts.PREPARE` to `parts.REPORT`) and the gate and coding directories by one function (`state.review_dir`) instead of the numbers 4, 5 and 6 and three copies of the search.
  - Removed as dead: `preflight._version`, `detected.STATES`, `guide.LEADS`.
  - The Stop block of an unapproved agent says once what to do (`agents.RESTART_SENTENCE`: stop the interface with Ctrl-C and run `babregen-slm start` again), not "Open a second terminal". The sidebar of the site names the tutorial and the study page by their titles.
- The log of the test suite is no longer taken for done when the suite fails. The step that writes `pytest.log` runs the tests, keeps the log in the directory of its job, and moves it to `<study>/setup/pytest.log` only if pytest ended with the code 0 and the last line counts only passed tests (`guide.passed_only`). Otherwise the job fails, its page shows the end of the log, and the page "Study" says that the test suite does not pass, that no run may start, and offers "Run the tests again". A `pytest.log` that is there and does not pass (`guide.stale_log`) counts as not there, the page says so, and the press writes it again. A log that passes is never replaced.
- The tests run in the environment of the project: `uv run pytest -q -p no:cacheprovider` in the project root if there is a `uv.lock` or a `pyproject.toml` and uv is on the path, and `python -m pytest` of the interface otherwise. The page names which one it uses. `routes.setup_test_command` takes the project root. The steps `score`, `mutate`, `local` and `rescore` start `python -m babregen` with the interface's interpreter, and babregen scores with `<root>/.venv/bin/python` if it exists and with that interpreter otherwise, so they have the defect only in a project without `.venv`. This is not changed here.
- One highlighted control on a page. Every button that is not the control of the lead block, such as "Explain this step" and "Ask" of the coach, is outlined and not filled. The setup page and the page of a review directory have their control in a lead block.
- A push that git refuses for a name conflict (`study` against `study/v1`, in the form of the remote and of the clone) or because the account may not push gets one plain sentence after the words of git (`commit.explain_refusal`). The commit is kept, and the page of the failed push has the one control "Push again".
- The help for a failed intake names the submit of the review page as the default and the folder `~/Downloads` only for the fallback without the interface.
- The walk of the setup page, the freeze and the first part of the study (2026-12-13), twelve findings:
  - A press of the freeze block that ends `ok` ("Create the branch study", "Hash the model file and write model-sha256.txt") leads back to the setup page by an HTTP redirect on the next load of its job page, and the setup page says in one line what the last press did ("Last press: now on the branch study.", "Last press: regen/runs/study/setup/model-sha256.txt written, hash f471a0c2…"). A press that fails stays on its page, with one link back to the freeze as its highlighted control. The job stays in History, whose links are `/jobs/<id>?stay=1`: with `stay` the page of the job is shown instead of the redirect. The hash press records `press = "freeze"` in its inputs. `freeze.create_branch` ends a refusal as a failed `Outcome` and no longer raises.
  - The row "model file and hash" reads the hash file where the freeze block reads it (`regen/runs/study/` if no study is named), shows the hash, and before the hash exists says that the block of the freeze below computes it.
  - Files of the setup that the interface wrote and that are new (`model-sha256.txt`, `pytest.log` below `<study>/setup/`) are no longer a "differs" of the row "project": the row says that they go into the commit of the reproduction and is `ok`. Any other uncommitted file keeps the old behaviour.
  - While the project has templates and the study is not frozen, the setup page names one record: the section "The protocol and the study directory" is not shown, and the rows "protocol record", "study directory", "plan" and "freeze tag" name what the freeze writes, in the new state `by the freeze` (`detected.BY_THE_FREEZE`). After the freeze the section is back. `POST /project` is unchanged. New: `freeze.Offer.pending`, `freeze.BACK_LEAD`, the parameter `freezing` of `detected.findings`.
  - The result page of a step shows the seven parts (`Prepare` to `Report`) and names the next part in its link, "Back to the study. Next: Prepare". The line of ten stages is removed from the page Study and from the pages of results: `routes.steps_html` is removed, and the table "The stages of the study" in the details stays. `StudyState.sentence` is removed: the sentence of a part is made in `routes` with `parts.sentence`, which has the new field `tests`.
  - After a part is complete the page says "Last part: Prepare, finished."; the line "Last step: ..." stays for a part that stopped or failed.
  - The stages "gate" and "coding" say "none needed" only when the mutation report of every unit of the plan is there and every planned run has ended; before that they say "not known yet: the mutation analysis has not run" or "not known yet: 3 of 41 runs have ended".
  - The text of the candidates says how many controls are made from the package and how many come as files: "4 of the 7 controls are made from the package; the other 3 come with the project as files."
  - The job record of the step that writes `pytest.log` holds the test command as `argv` (`Store.run` and `web.start` take `argv`), its page shows it as "Command", and the sentence of Prepare names it ("runs the test suite with uv run pytest …").
  - The block of the hash says once that the hash is not computed.

### Added
- The part Coding is a part like the Gate: the press "Coding" starts the coding of the rejected runs (`coding start`, every rejected run of the study) and builds the page of the own answers (`coding page`), and stops there, because the own answers come first and no proposal exists yet. The submission of that page takes the answers in, commits `coding: own answers` and pushes. The press "Continue: Coding" then runs the proposing agent (`coding-propose`), the checking agent (`coding-check`), `coding check` and `coding page` for the final answers, and again stops; its submission commits `coding: final answers` and pushes. The sentence of the press names both commits and the push beforehand. No new command of babregen is needed: the order of the tutorial is the order of the chain. The agents are jobs of the kind `agent` with an argument list from `regen/agents.toml` and a hidden log; the check of the chain names a number of problems and nothing else; the chain does not start an agent before `answers-own.toml` is committed (`reviews.agent_allowed`), and a step that it ran and that left the coding as it was (an agent that wrote no file) ends it, so no agent runs twice. When no run was rejected the part is "not needed" and Report is next, as before. Added: `parts.coding_step`, `Chain.ran`, `reviews.coding_machine_next`, `review_pages.prepare_agent` (with `AgentCall` and `AgentRefused`, which the button of the agent now uses too). The page of a directory of the study that has no button of its own at its step (the agents, a complete gate or coding) has one highlighted link to the page Study, and the pages of the jobs `agent` and `coding-check` lead back to the study.
- The freeze of a study is done on the setup page by presses. If the project has `templates/study/protocol.toml` and `templates/study/plan.toml` (babregen-examples from the tag `babregen-v0.15.0`) and no tag is on the commit that added the record, the page shows a block "Freeze the study" and writes nothing before a press. The block shows the whole record as babregen will write it: id, tag, title, driver, the full text of the decision with `{model}` and `{model_sha256}` filled in (in an open section), the approver (`git config user.name`), assumes and evidence. It also shows the table `[plan.generator]` as it will be written, with the model that the model server has loaded and the hash that the setup wrote in the place of the values of the template. The one press "Freeze the study as NAME" copies the template files that exist (`README.md`, `deviations.toml`, `propose_gate.py` and `propose_coding.py` to `regen/runs/study/`, `agents.toml` to `regen/agents.toml`), writes the record with `babregen.new_decision`, writes `regen/ui.toml` with `babregen.studyplan.write_ui`, runs `babregen check --strict`, makes one commit `study: protocol <id> and plan` of exactly these files and sets the annotated tag of the template on it. It is one job with fixed steps, each babregen or git with an argument list. A repeated press skips what exists and is equal, and a press after a failure goes on where it stopped. The request carries only a hash of the previewed record, plan and file list, and a press whose hash is not the one of the preview now is refused with 409. A tag that exists elsewhere, a record or a file that exists and differs, a tracked file that is changed outside the files of the freeze, and a missing name in git stop the press before anything is written.
- Two more presses serve the freeze: "Hash the model file and write model-sha256.txt", which the freeze waits for if the hash is not computed, and "Create the branch study" (`git switch -c study`) for a detached head. The result of the freeze offers, as its one highlighted control, "Push the branch and the tag NAME to REMOTE" (two git commands, never forced). For a branch without an upstream the first push publishes the branch first and then the tag. The page "Study" leads to the block while the study is not frozen. Added: `babregen_slm.ui.freeze`, `babregen_slm.ui.freeze_pages`, `commit.run_git`, `commit.git_text`, `guide.freeze_action`, `guide.FREEZE_HREF`, `html.external` and the routes `POST /freeze`, `POST /freeze/hash` and `POST /freeze/branch`.

### Breaking
- The draft commands are removed, without an alias: `draft-deviation`, `draft-intent`, `draft-decision` and `suggest-evals`, and with them the module `babregen_slm.authoring` (`SlmAuthor`, `IntentDraft`, `DecisionDraft`, `AlternativeDraft`, `UnitInspection`, `SchemaValidationError`, `inspect_unit_ast`, `critique_vague_invariant`, `render_intent_toml`, `render_decision_toml`, `validate_intent_item`, `validate_decision_draft`, `write_intents`, `write_decision`, `fold_prose`, `frozen`) and the import `authoring` of `cli` in `regen/architecture.toml`. The command line has three commands: `start`, `ask` and `diagnose`. A record is written by babregen (`babregen add-intent`, `babregen new-decision`, `babregen add-deviation`) and not by this package. `SlmCoach.draft_deviation` stays: the form of the page "Coach" uses it.
- `babregen_slm.ui.sections` is folded into `babregen_slm.ui.commit`, which is now the one module of what goes into a commit: `commit_block`, `commit_job`, `push_block`, `push_job`, `branch_block` and `branch_job` are names of `commit`. No behaviour changes.
- Removed because nothing in the package used them: `ui.config.write_machine` and `ui.config.dump_machine` (the interface only reads `machine.toml`, and a person writes it in an editor; the tests have `tests/machine_file.py`) and `ui.status.MACHINE_PARTS` (`routes.MACHINE_PLACES` is the list in use).
- `babregen-slm start` is the one command for the interface and replaces `web` and `preflight`. Both are removed, without an alias and without a switch: `babregen-slm web ...` and `babregen-slm preflight` are now an unknown command. The options of `web` that stay have their names: `--port N`, `--no-browser`, `--check`, `--mock-model`. The option `--approve` is gone, because `start` asks for the approval itself (see below); the option `--mock-slm` of the request is `--mock-model`, as before.
- `start` checks, in this order and with one line each (`ok ...` or the remedy as one sentence with exit code 2): `git` on the path, `uv` on the path, babregen installed and at least `preflight.MINIMUM_BABREGEN`, and the root a babregen project (`regen/architecture.toml`) inside a git work tree. A model server that does not answer is no error. A directory without `regen/architecture.toml` used to get the setup page with a hint; it is now refused.
- A project with `pyproject.toml` or `uv.lock` and no `.venv/bin/python` would be scored with the interpreter that runs babregen. `start` says so, shows `uv sync` (in the root) and asks `Run it now? [y/N]`; it runs the command as an argument list after `y`, and ends with exit code 2 and the command after any other answer or without a terminal.
- `start --example [DIR]` is for a person without a project: it shows `git clone --branch babregen-v<installed version> https://github.com/bartzandbartz-research/babregen-examples.git DIR` and `uv sync` in `DIR/mathregen`, asks `Run them? [y/N]`, runs them as argument lists, and goes on with that project. `DIR` is `./babregen-examples`; one that exists is refused, and nothing is overwritten or deleted. Without a terminal it ends with exit code 2 and the commands.
- `start` asks for the approval of the agents of `regen/agents.toml` on the terminal, with the code of the former `web --approve` (`ui.agents.approve`): each command is shown with its argument list, and it needs a person at a terminal. No flag, variable or page approves. Without a terminal the interface starts and says that the buttons of the gate and the coding stay disabled until `babregen-slm start` is run in a terminal.
- The press of the freeze copies `regen/agents.toml` after the start, and the approval is asked at the start only. The page of the result of a freeze with agents that wait for the approval, the part Gate and the page of a coding say it in one sentence (`ui.agents.RESTART_SENTENCE`): "Stop the interface with Ctrl-C and run babregen-slm start again: it asks you to approve the agents of regen/agents.toml on the terminal." There is no approval in the browser.
- The messages of the server begin with `babregen-slm start:` and not with `babregen-slm web:`. The command that the pages name for the approval is `babregen-slm start` (`ui.agents.APPROVE_COMMAND`).
- Removed from `babregen_slm.preflight`, because only the command `preflight` used them: `run_preflight`, `check_lms_loaded`, `parse_lms_ps`, `CheckResult`, `LoadedModelInfo`. Added: the module `babregen_slm.start` (`start`, `Console`, `run_argv`, `EXAMPLES_URL`, `EXAMPLE_PROJECT`, `DEFAULT_EXAMPLES`), `ui.agents.unapproved`, `ui.agents.RESTART_SENTENCE` and `ui.freeze_pages.approval_lead`.
- A study is done in seven parts, and one press does a part. After the freeze, the page "Study" shows the parts Prepare, Calibrate, Run, Reproduce, Gate, Coding and Report as a short list, and one highlighted control: the press of the part that is next. The text of the press says what it does, with the commit and the push it ends with, the real number of files, the branch and the upstream. The server takes the steps of the part one after the other, ends the part at the first failure, the first verdict that deviates, a step that is the person's, a strict check with findings, or a file that no step of the machine part writes, and never crosses into the next part. "Stop after this step" ends it early, and a restarted server offers "Continue: PART". Everything else that the page showed, the line of stages, the table, the results and the single steps, stands in one closed block "Details", where the step that is next is still reachable as "Run only this step" and is never highlighted. A person who led a whole study through the browser pressed 41 times from the freeze to the coding. The same study is now 11 presses to the end of the gate, and one more for the report.
- Prepare writes `pytest.log` and `model-sha256.txt` and compares the hash with the plan. Calibrate writes and scores the controls, runs the mutation analysis of every unit and the canary. Run starts every run of the plan. Reproduce scores every final candidate again, replaces the home directory in the logs, checks the records strictly, commits the machine part in one commit and pushes it. Gate prepares the gate, commits and pushes the seal and builds the blind page, and stops before the rating, so that no proposal, verdict or reason is shown before babregen puts it on a page. Report writes the report with its figures, commits its files and pushes. The part Coding is not a chain: its page and its answers are the person's, and the page "Study" keeps the blocks of its start and its agents.
- The terminal listings are gone from the pages. The setup files are written by the press of Prepare, and the block of the setup page no longer shows `mkdir`, `shasum` and `uv run pytest`. A terminal block stays only for the steps that have no button: the approval of an agent command (`babregen-slm web --approve`), the table `[plan.generator]` that `babregen plan FILE` writes, candidates of controls that the plan names no source for, and a hash of the setup that differs from the plan.
- A job inside a chain says "Part N of 7: PART, step k of m" and leads back to the page "Study". It never highlights a step of the chain.
- The state of the study is made once for each request (`babregen_slm.ui.state`), so that the page, the lead of a job page and the coach tell the same. A test counts one call of `guide.next_action` for `GET /study` and for a job page.
- The chain of runs is replaced by the one chain of a part. Removed: `routes.start_next`, `routes.chain_after`, `routes.POST /study/chain` with the values `on` and `off` (the route stays and ends a chain after the step that runs), `Runner.after`, the fields `chain`, `chain_note`, `chain_failed` and `chain_at` of `web.App`, `guide.setup_commands`, `guide.SETUP_NOTE` and `guide.decide` (replaced by `guide.changed_files`). Added: `babregen_slm.ui.parts` (`PARTS`, `Part`, `part_of`, `step_of`, `sentence`, `GATE_STEPS`), `babregen_slm.ui.state` (`StudyState`, `study_state`, `of_request`, `report_files`), `babregen_slm.ui.chain` (`Chain`, `Ended`, `Halt`, `Step`, `press`, `stop_after`), `routes.advance`, `routes.STUDY_MESSAGE`, `review_pages.page_work`, `review_pages.commit_work` and the route `POST /study/part`. The check of the hash of the setup against the plan now comes before the controls and no longer after the candidates.

- The interface works with babregen 0.14, whose `regen/ui.toml` has no key `pilots`. A study is the only kind of work, so the choice of pilots is removed. The start page has the form of the protocol record and the study directory and nothing else. The route `POST /pilots`, the counter "pilots" of the top bar and the kind of job `pilots` are gone. The overview shows one table for the project, with a row for every module below the package directory of `regen/architecture.toml`, and the list "unrecorded" of the steps takes the same modules.
- Removed from `babregen_slm.ui`: `status.PilotStatus`, `status.pilot_status`, `project.Package`, `project.packages`, `project.pilot_modules` and the field `pilots` of `steps.Context`. Added: `status.project_rows` and `project.project_modules`.
- A run takes the model, its SHA-256, the context length, the template and the reasoning mode from the table `[plan.generator]` of `regen/ui.toml`, and from nowhere else. The page "Settings" is removed, with the routes `GET /settings`, `POST /settings` and `POST /settings/hash`, the entry "Settings" of the top bar and the button "Use these values". A person no longer compares values with the protocol record by eye: the interface compares and shows a difference only if there is one. `babregen local` has no sampling option in the table, so a run takes the defaults of the command for temperature, top-p, top-k and the scoring time limit, and the attempts of the plan.
- A project whose `regen/ui.toml` has no table `[plan.generator]`, or whose table leaves one of the five values open, cannot start a run from the interface. The page "Study" and the step `local` name the file and the table and give the command `babregen plan FILE`. No fallback to earlier settings is left.
- `machine.toml` holds the port and `[local] endpoint` only. A file of an earlier version that still holds `model`, `model_sha256`, `context_length`, `template` or `reasoning` is refused when the server starts, with a message that names the file and the lines to delete. No value of those lines is read.
- The guard before a run is automatic. The model server must have the model and the context length of the plan loaded, as before, and the hash in `<study>/setup/model-sha256.txt` must equal `model_sha256` of the plan. A difference stops the page "Study" and the step `local` with a message that names both values and both sources. The button of the setup page writes the hash only if it equals the hash of the plan.
- Removed from `babregen_slm.ui`: `config.TEMPLATES`, `config.REASONING`, `config.machine_from_fields`, the fields `model`, `model_sha256`, `context_length`, `template` and `reasoning` of `config.LocalOptions`, `guide.GENERATOR_KEYS`, `guide.generator_differences`, and `routes.settings_page`, `routes.post_settings`, `routes.post_hash` and `routes.loaded_models`. `routes.server_ready` takes the `steps.Context` in the place of the options of `local`. Added to `babregen_slm.preflight`: `generator_gap` and `setup_hash_gap`. The kind of job `settings` and the state `settings` of the page "Study" are gone, and the states `generator` and `setup-hash` are new.
- The dependency floor is `babregen>=0.15.0`: the interface uses `babregen gate prepare`, the form of a review page, and the sampling of the plan.
- One setup page at `/` replaces the pages "Start" and "Overview". It is the first page of the interface and the page that the browser opens. Its table "What the interface found" has one row for each detected value: babregen, the project with its git branch, its working tree and its upstream, the person (`git config user.name`), the package under study, the protocol record, the study directory, the plan, the model server with the model it has loaded, the model file with its hash, and the freeze tag. A row has the name, the value, the source and the state (ok, missing or differs, with one sentence if it is not ok). A value that cannot be read is a row and no error page, and a model server that is down is a row with the link "Check again". The page never computes a hash: it shows the hash that the setup of the study wrote, or "not computed yet". Below the table stand the one next action of the study, the form of the protocol record and the study directory, which are the only values a person chooses there, and the table of the modules in a closed section.
- The route `GET /overview` is removed, and so are the entries "Start" and "Overview" of the top bar, which now links "Setup", "Study" and "History". Every link that led to the overview leads to the page "Study", and the result page of every job, a push included, links "Back to the study". The table of the stages with the step that takes each stage on moved from the overview to the page "Study". The overview section "Study" with its typed block is gone, because the block of the next action says the same.
- Removed from `babregen_slm.ui`: `routes.start_page`, `routes.overview_page`, `routes.landing`, `routes.OVERVIEW_REFRESH` and the page functions behind the section "Study" of the overview. The server redirects a launch address to `/`. Added: `babregen_slm.ui.detected` (`Finding`, `findings`, `read_ui`, `read_machine`), `commit.repository` and `commit.Repository`, `preflight.setup_hash`, `routes.setup_page` and `web.is_typed`. The setup page holds a field, so a pending answer of the coach no longer reloads it.
- `lmstudio.model_files` never lists a file whose name starts with `mmproj-`. Such a file is the projector of a vision model and no model, and the setup step offered it for the hash.
- Submitting the answers of a review page takes them in, commits, and pushes, without a further press. This replaces the rule that nothing is committed or pushed without a click that names it: the one click, on the button of the page, names all three, and the interface says so before the page is opened. The block that links the page states, with the real file names, the branch and the upstream, "Submitting the answers on that page takes them in, commits rating-blind.toml and gate-blind.html on main and pushes to origin/main." For a branch without an upstream it says that the push is offered afterwards. The commit is the one that the commit button of the step makes, with the same files and the same message. If babregen refuses the answers, nothing is committed and the result links back to the page. If the push fails, the commit stays and the result offers "Push again". Without an upstream no push is tried, and the first push of the branch is the next control.
- The interface serves the review page of the open stage at `GET /review/<id>/<page>.html` and takes its form at `POST` to the same address. The route serves only the five page files that babregen writes for the stages, only for the stage that is open for answers, and only if the bytes equal the rebuild. The policy of that response allows the form to post to its own address (`form-action 'self'`, in the place of `'none'`) and still allows exactly its own inline style and script by their SHA-256 hashes, with no connection, no frame and no `style` attribute. That POST carries no form token, because the page is sent byte for byte and its hash is the hash of the file. It needs the session cookie, an `Origin` header that is exactly the own origin, `Sec-Fetch-Site: same-origin` if the browser sends it, the hash of the page file in `page_sha256`, and the intake as the next step. Its body holds at most 1 MiB, as an upload does. Every other POST still needs the token.

### Changed
- The row "freeze tag" of the setup page no longer says "not found by the interface". It lists every tag that points at the commit that added `regen/decisions/<protocol>.toml`, with that commit, so a study that was frozen in a terminal is found as well. The row "protocol record" links the freeze if the record is missing and the project has the templates. `routes.post_study_setup` and the new press share `freeze.write_model_hash`.
- The gate is prepared by one press. When the next action of a study is the gate, the page "Study" offers "Prepare the gate", a step that runs `babregen gate prepare <study>/gate <reports with survivors> -- <argv of gate-propose>` with an argument list and no shell. The job page shows the lines of babregen, which are counts, and then the next action, the commit of `seal.toml`. A second press on a sealed gate changes nothing. A preparation that was interrupted or failed is offered again as "Prepare the gate again", with the message of babregen, which names the stage and the path of the log and never its content.
- `regen/agents.toml` has a third role, `gate-propose`. Its words `{stage}` and `{dir}` are passed on to babregen unchanged, and `{model}` is replaced by the model of `[plan.generator]` in `regen/ui.toml`. `{model}` is available to the roles `coding-propose` and `coding-check` too, so the file need not name the model. A role that names `{model}` while the plan names no model is not run, and the page says so. A missing role is a "Stop" that names `regen/agents.toml` and the role, and an entry that is not approved is a "Stop" with the command `babregen-slm web --approve`, which stays a step of a terminal.
- The page of a gate directory says, for the steps before the seal, that the page "Study" takes them. It shows no command and no brief for them. The last commit of a gate takes `sealed/propose-first.log` and `sealed/propose-second.log` along if they exist, so that no untracked file is left. No page serves, lists or links these logs, and no page shows a verdict, a reason or any content of `sealed/` before the last rating.
- The one action of a stage is "Rate the survivors (stage N of M)" for a gate and "Code the rejected runs (own answers)" for a coding. The number of stages is told once the status knows it, so the blind stage reads "stage 1". Before the page is built the action is a button that builds it, on the page of the directory and on the page "Study". After that it is the one highlighted link to the served page, which opens in a tab of its own, so the tab of the interface stays. The upload of a downloaded file and the commit button of the directory page stay for a page that was opened as a file and can only download, in a closed section "Without the interface: download and take in a file".
- A new kind of job, `review-submit`. Its page shows the next action of the study as its one highlighted control, or "Push again", or the first push of the branch, or, after a refusal of the answers, the link back to the review page. `POST /push/<job>` accepts a submission that committed and failed to push. Added: `reviews.rate_label`, `reviews.submit_files`, `server.SUBMIT_PATH`, the field `post` of `guide.Action` and the argument `label` of `sections.push_block`.

### Removed
- The operator of a gate in a terminal and everything that served it: the block "This step has no button. You type it in a terminal." for the gate, the script `operate_gate.sh` of the examples, `status.operator_lines`, `status.GATE_COMMANDS`, `status.waits_for_operator`, `status.OPERATOR_NOTE`, `status.OPERATOR_SCRIPT`, `status.OPERATOR_STEPS`, `status.AFTER_SCRIPT`, `status.START_NOTE`, the fields `Stage.command`, `UnitRow.hint` and `UnitRow.command`, `guide.WHO["operator"]`, the operator steps of `reviews`, `review_pages._operator`, and the reload of the page "Study" while a gate waits for the operator. The refusal of a role for the gate in `agents` (`GATE_ROLES`) is gone.
- `reviews.Step` has the fields `who` and `text` only. `agents.expand` takes a mapping of the values for a role, and `agents.PLACEHOLDERS` is a mapping from a role to its words. Added: `agents.GATE_ROLE`, `agents.CODING_ROLES`, `agents.APPROVE_COMMAND`, `agents.NotApproved`, `agents.require`, `agents.command_of`, `agents.plan_model`, `status.PREPARE_STEPS`, `reviews.PREPARE_TEXT`, `reviews.PROPOSER_LOGS`, `results.collect_gate_prepare` and the step `gate-prepare`.

## [0.2.0] - 2026-12-11

Version 0.2.0 follows a review of 0.1.0 on 2026-12-11. The package is now the graphical interface of babregen in the browser plus a small local language model as coach. babregen decides and checks, in a terminal. This package drives babregen and never replaces its checks.

### Breaking
- The cockpit of 0.1.0 and its workflow are removed (see Removed). `babregen-slm web` now starts the interface that was `babregen ui` up to babregen 0.11.1. Its options are `--port N`, `--no-browser`, `--approve`, `--check` and `--mock-model`. The option `--live` is removed.
- The package has one runtime dependency, `babregen>=0.12.0`, and needs Python 3.13 or newer. Version 0.1.0 had no runtime dependency and needed Python 3.11.
- The settings of a machine are kept in `machine.toml` below the git directory. The plan of a study is the tracked file `regen/ui.toml`, which `babregen plan` writes too. The directory `.babregen-slm/` is no longer used.
- `draft-intent` and `suggest-evals` take the unit as an argument, and `draft-decision` takes the id as an argument. The option of the fixed answer is `--mock-model` and stands after the command.
- No command of this package runs a step of a study. The interface does that by a button, and babregen does it in a terminal.

### Added
- The interface, `babregen_slm.ui`, moved here from babregen (`babregen.ui` of babregen 0.11.1) with its tests and its unit records: the start page, the page "Study" with the one next action, the overview, the steps, the jobs, the settings, and the pages of the gate and the coding. The review page is served by the interface, the answers file is taken in through a file chooser, and each commit of the evidence chain is a button with a fixed list of files. `gate assign` and `gate seal` stay in a terminal.
- The page "Coach" (`/coach`, `/coach/ask`, `/coach/diagnose`). Every question is a job, so the list of jobs records what was asked and what was answered.
- `babregen_slm.preflight.require_babregen` checks the installed babregen at every start of the command line. It refuses a missing babregen and one that lacks the module `babregen.studyplan` or `babregen.studyfacts`.
- `make guard` checks that babregen is the one runtime dependency, and `make records` lets babregen check the records of this package in `regen/`.
- The decision record `regen/decisions/interface-from-babregen.toml`.

### Fixed
- The state of a study comes from babregen (`babregen.studyplan`, `babregen.studyfacts`). The state machine of 0.1.0 named the files of a study with the full unit name (`mathregen.fibonacci`) where babregen uses the last part (`fibonacci`). It saw a finished study as not started and offered to run it again.
- The server follows the rules of the interface of babregen: the exact `Host`, a launch token that is valid once, a session cookie, the own `Origin` and a form token for every POST, a body of at most 64 KiB, and a fixed route table. The cockpit of 0.1.0 executed commands for any web page: a POST from another origin without a token ran, and a negative `Content-Length` crashed the handler.
- The blinding of a gate rests on what the coach is given. The coach opens no file, and while a gate is blinded the output of a command is not passed to the model. The blinding of 0.1.0 was a filter of file names and question words, which a hard link or a rephrased question passed.
- `draft-decision --write` creates a record through `babregen.write.new_decision` and never replaces a record that exists. In 0.1.0 it overwrote one.
- `draft-intent --write` appends through `babregen.write.add_intent` and refuses new items once the study holds results.
- The check of the home path in `preflight` only reads. The command `scrub-home` of 0.1.0, which could rewrite files that are bound to a hash, is removed.
- `draft-deviation` keeps the words of the person in the block and prints the wording of the model beside it. In 0.1.0 the wording of the model replaced the words of the person in the block.
- The documentation no longer calls a log immutable. The audit log of 0.1.0, a plain file `audit.jsonl`, is removed.

### Removed
- The modules `web.py` (the old cockpit: a single page, no token, no check of `Origin` and `Host`), `workflow.py` (a state machine of its own with 11 stages), `session.py` (the file `session.toml`), `plan.py`, `executor.py` (the file `audit.jsonl` and the approval digests), `blinding.py` and `invariants.py`.
- The commands `init`, `status`, `show-config`, `next`, `run`, `scrub-home`, `draft-protocol`, `find-intake` and `interactive`.
- The documentation pages of the removed workflow: the sandbox tutorial, the walkthrough and the recipes.

## [0.1.0] - 2026-12-11

### Added
- **Persistent Session Store (`SessionStore`)** replacing all 10 ephemeral tutorial shell variables (`MODEL`, `MODEL_FILE`, `SHA`, `PROPOSER`, `A`, `G`, `C`, `GEN`, `ARCHIVE`, `PUBLISHED_TAG`) with `.babregen-slm/session.toml` and `(size, mtime)`-cached SHA-256 verification.
- **Thin Contract with `babregen`:**
  - `babregen --version` preflight compatibility check (`>=0.11.0, <0.12.0`).
  - Dynamic study-plan loader (`plan.py`) reading controls, units, seeds, repetitions, timeouts, and setup files from `regen/ui.toml` or `templates/study/plan.toml` when present.
- **11-Stage Deterministic Workflow Engine (`WorkflowEngine`):**
  - Modular per-stage action planners with automatic disk/git state detection across Stages 1–11.
  - Resumable Stage 7 batch queue (`run --limit N` support; never repeats completed runs; retries only retryable aborts up to `max_tries`; hard-stops on `internal`, `egress`, `model_mismatch`).
  - Explicit Stage 10 handling separating real rejected-run coding from opt-in practice coding (`--practice-coding`).
- **Preflight & Invariant Guards (`InvariantGuard`):**
  - Tool, git identity, project-root layout, freeze readiness, remote publish collision, idempotent `lms ps` duplicate detection (`:2`), `$HOME` leak scanning/scrubbing excluding hash-bound files (`scrub-home`), and exact-hash intake download matching (`find-intake`).
- **Mutation-Gate Blinding Firewall (`BlindingFirewall`):**
  - Structurally blocks file reads, context snippets, UI output, and SLM prompts from accessing `gate/sealed/` (`first.toml`, `second.toml`, `assignment.toml`) until `verdicts.toml` is written.
- **Approval-Gated Executor (`ApprovalExecutor`):**
  - Exact `argv` execution (`shell=False`) with SHA-256 approval digests, `--dry-run` preview mode, and immutable `.babregen-slm/audit.jsonl` audit trail.
- **Bounded Local SLM Coach & Record Authoring (`SlmCoach`, `SlmAuthor`):**
  - Loopback-only LM Studio client targeting small local open-weight models (`127.0.0.1`, `localhost`, `::1`; zero cloud/frontier APIs; zero `json_schema` reasoning quirks; `--parallel 1` mutual exclusion lock) with an instant deterministic offline troubleshooting knowledge base.
  - Interactive `draft-intent` assistant (AST-only inspection, vague-invariant critique, strict `babregen.spec` single-paragraph TOML validation, approval-gated `--write`, plus Web Cockpit `POST /api/draft-intent` panel), `draft-decision` provenance assistant, `suggest-evals` durable `@pytest.mark.regen` checklist generator, parameterized 13-clause `draft-protocol`, and `draft-deviation`.
- **Dual Frontends & Usability:**
  - Interactive CLI Copilot (`babregen-slm`) with `show-config`, `run --limit N`, and friendly first-run notices when `session.toml` has not yet been initialized.
  - Loopback Local Web Cockpit (`babregen-slm web`) with live-mode confirmation dialogs, active plan-source & session badges, and quick-ask starter chips.
- **Quarto Documentation & Packaging:**
  - Zero-dependency `uv_build` PEP 621 packaging (currently guarded with `Private :: Do Not Upload` for private pre-release), Quarto website (`_quarto.yml`, `index.qmd`, `docs/*.qmd`, `docs/pre-render.py`), and self-contained `Makefile` (`verify`, `test`, `doc`, `doc-check`, `doc-publish` via `scp`, `build`).
