# From plan to release

How a change reaches users. The maintainer merges locally; everyone else opens a pull request from step 5.

1. **Plan.** Write down what changes, what it touches and how it will be checked. A choice that is costly to undo gets a record in [decisions](decisions).
2. **Branch** from an up-to-date `main`: `feat/`, `fix/`, `docs/` or `chore/` and a short name.

   ```sh
   git switch main
   git pull --ff-only
   git switch -c fix/short-name
   ```

3. **Change** the code, its tests and its pages in the same commit. The tables in [AGENTS.md](../AGENTS.md) say which page goes with what.
4. **Check** locally, read the whole diff, and open the page in a browser if the screen changed.

   ```sh
   ruff check . && ruff format --check .
   pytest
   node --test tests/js/*.test.mjs
   ```

5. **Push the branch** and wait for the Tests workflow to pass. It covers Windows, Linux, macOS, the container and `Transcriber.exe`.

   ```sh
   git push -u origin fix/short-name
   ```

6. **Merge locally.** With `--ff-only`, the commit on `main` is the one that was tested. If `main` moved, merge it into the branch and repeat steps 4 and 5.

   ```sh
   git switch main
   git pull --ff-only
   git merge --ff-only fix/short-name
   ```

7. **Push `main`, which is the deploy.** Once the tests pass again, the workflow replaces the public `Transcriber.exe` in the `latest-build` pre-release. An agent asks the maintainer before this step, every time.

   ```sh
   git push origin main
   ```

8. **Check what was published:** the Tests workflow is green, and the notes of the [latest build](https://github.com/BrendownFerreira/transcriber/releases/tag/latest-build) name the new commit.
9. **Delete the branch.**

   ```sh
   git branch -d fix/short-name
   git push origin --delete fix/short-name
   ```

If a published build is broken, `git revert` the commit and go through the same steps. Never force-push `main`.

## A numbered version

1. Set `__version__` in `transcriber/__init__.py` and date the entry in `CHANGELOG.md`. Take that change through the steps above.
2. Push the tag. It publishes the container image and a release with `Transcriber.exe`, using the changelog entry as its notes.

   ```sh
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```

## Keeping these pages true

- A page changes in the same commit as the code it describes.
- A new page is added to the [index](README.md). `tests/test_docs.py` fails on a page missing from it, on a broken link, and when `AGENTS.md` passes 150 lines.
- `AGENTS.md` stays a map: a new explanation goes in the page that owns the subject, with at most one line there.
- A decision record is not rewritten when the decision changes. Add a new one and mark the old one as replaced.
