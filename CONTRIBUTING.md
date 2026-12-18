# Contributing to snappi-ixnetwork

Thank you for contributing. This guide is for external contributors who submit code by forking the repository.

`snappi-ixnetwork` converts [snappi](https://github.com/open-traffic-generator/snappi) (OTG) API calls into [ixnetwork_restpy](https://github.com/OpenIxia/ixnetwork_restpy) calls against a live IxNetwork API server. There is no simulator, so most changes must be verified against a real chassis and IxNetwork. That is why the rules below ask for test evidence.

| Repository | Purpose |
| --- | --- |
| [snappi-ixnetwork](https://github.com/open-traffic-generator/snappi-ixnetwork) | This repo: the OTG to IxNetwork conversion layer |
| [models](https://github.com/open-traffic-generator/models) | OTG model: where API fields are defined |
| [snappi](https://github.com/open-traffic-generator/snappi) | Generated SDK built from the model |


## How to submit

1. Fork the repository and create a branch from `main`. Use a descriptive name, for example `fix-flow-metrics-before-start`.
2. Make your change and test it as described below.
3. Open a pull request from your fork to `main` and fill in the sections required for your change type.
4. A maintainer reviews the PR and runs CI. CI does not run automatically on fork PRs, so please be patient. Do not expect a merge until the review is complete and CI is green.

Keep each PR focused on one bug or one feature. Reference the related issue, for example `Fixes #123`.

## Development setup

Make sure `python` and `pip` are installed. Depending on your system, use
`python3` or the absolute path to the Python executable instead of `python`.

Create and activate a virtual environment:

```sh
python -m pip install --upgrade virtualenv
python -m virtualenv env

# Linux
source env/bin/activate

# Windows
env\Scripts\activate
```

If you do not activate the environment, run `env/bin/python` on Linux or
`env\Scripts\python` on Windows instead of `python`.

Install the prebuilt dependencies and the project:

```sh
python -m pip install --upgrade -r requirements.txt
python -m pip install --upgrade -e ".[testing]"
```

The editable install is required. The tests import the installed package, not the local `./snappi_ixnetwork` folder.

Before you push, run lint. It applies `black` (line length 79) and then `flake8`:

```sh
python do.py lint
```

### Code conventions

- Map protocol fields with the class-level attribute dicts and `Base.configure_multivalues(snappi_obj, ixn_obj, attr_map)`. Do not hard-code value translations inline.
- Use explicit checks: `if x is not None:`, never bare truthiness on values that may be `None`.
- Public API methods wrap their work in `try/except` and raise `SnappiIxnException`: `400` for bad input, `500` for IxNetwork-side errors.
- In the device build phase, do not call IxNetwork REST. Build the config tree and let the single `ImportConfig` push apply it.
- Register every named object in `IxNetObjects` so traffic endpoints can resolve it.

For example, use an explicit check:

```python
test = None
if test is not None:
    print("test is not None")
```

Do not rely on implicit truthiness for values that may be `None`:

```python
test = None
if test:
    print("test is not None")
```

## A. Bug fixes

Open the PR with the following sections. A PR without them will be sent back.

### 1. Summary
What is broken, and how to reproduce it. Include the symptom, the error text, the IxNetwork version and the linked issue number.

### 2. Code changes
What you changed and why. List the files and functions. Add a short before and after snippet when it helps the reviewer.

```python
# before
flow_row["transmit"] = "started" if is_transmitting else "stopped"
# after
# transmit was set from the traffic item's own state when the row was seeded
```

### 3. Impact
What else could be affected:
- Which protocols, flows or metrics use the changed code path.
- Any change to the output of `get_metrics` or `set_config`, or to the error messages.
- Whether the change is backward compatible.
- Which modes you checked (for example flow tracking on and off, or port mode and device mode).

### 4. Unit test
Add or update a unit test that fails without your fix and passes with it. Unit tests must not need a chassis. Use a stub or mock API, as in `tests/test_trafficitem_unit.py`.

```sh
python -m pytest tests/test_trafficitem_unit.py -sv
```

### 5. End-to-end test with pass log
Add or update an e2e test in the matching feature folder under `tests/`. Run it against a real chassis and IxNetwork, and attach the log of a passing run to the PR.

Point the tests at your setup by editing `tests/settings.json` (`location`, `ports`, `username`, `psd`, `speed`) or by passing `--location`, `--ports`, `--speed`, `--username` and `--psd` to pytest.

```sh
python -m pytest tests/<feature>/test_<name>.py -sv 2>&1 | tee e2e_pass.log
```

The log must show:
- The IxNetwork version and the chassis or port type used.
- The test names and a final `passed` summary.
- Nothing from `tests/settings.json` that is private. Remove passwords, user names and internal host names before you post the log, and do not commit your edited `tests/settings.json`.

If you cannot run on hardware, say so in the PR. A maintainer may then ask for help running it, but the PR will not merge without hardware evidence.

### Bug PR template

```markdown
Fixes #<issue>

## Summary
## Code changes
## Impact
## Unit test
<test names and result>
## E2E test (chassis + IxNetwork)
- IxNetwork version:
- Chassis / ports:
- Command:
- Result log: <attached or pasted, with secrets removed>
```

## B. New features

A new feature that needs a new or changed OTG field is done in two stages. Do not start the `snappi-ixnetwork` implementation first.

### Stage 1: OTG model PR

Open a PR in the [models](https://github.com/open-traffic-generator/models) repository. It must include:

- **The model change:** the new or changed fields, with their descriptions and constraints.
- **A code snippet** that shows how a user would set the new fields through snappi.
- **The use cases:** who needs this, what problem it solves, and an example of expected output such as a metric or state response.

```python
# example: a user enabling the new setting through snappi
config = api.config()
layer1 = config.layer1.layer1()[-1]
layer1.flow_control.choice = layer1.flow_control.IEEE_802_1QBB
layer1.flow_control.ieee_802_1qbb.pfc_class_3 = 3
```

Wait for the model PR to be reviewed and approved. The model maintainers may change the design. A model PR that is not approved cannot be implemented here.

### Stage 2: snappi-ixnetwork PR

After the model PR is approved and a snappi release contains it, open the implementation PR here. It must:

- Link the approved model PR.
- Bump the snappi version pin in `pyproject.toml` (and the requirements files, if they pin it) to the release that has the new fields.
- Meet **every criterion in section A**: summary, code changes, impact, unit test, and an e2e test against a chassis and IxNetwork with a pass log. For a feature, the summary is the feature description, and the impact section must state the effect on existing configs.
- Add a short usage example and a sample `get_metrics` or `set_config` result in the PR description if the feature changes any output.

## Review and CI

- A maintainer reviews the PR and runs CI. Expect review comments. To address them, clone your fork, check out the same branch the PR was opened from, make the changes there and push. The PR updates automatically, so do not open a new one.
- CI runs lint and the tests that do not need hardware. The CI command excludes the slow or manual markers: `pytest tests -m "not e2e and not l1_manual and not uhd"`. Chassis tests are not run in CI, which is why your pass log is required.
- The PR is merged only when review is complete, CI is green on the latest commit, and the required test evidence is attached. New commits after approval need a fresh CI run.

## Checklist before you open the PR

- [ ] `python do.py lint` is clean
- [ ] Unit test added or updated, and it passes
- [ ] E2E test added or updated, and a pass log from a chassis and IxNetwork is attached
- [ ] The PR has summary, code changes and impact sections
- [ ] For a feature: the approved OTG model PR is linked and the snappi pin is bumped
- [ ] No credentials, host names or edited `tests/settings.json` in the commit
