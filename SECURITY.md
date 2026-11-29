# Security policy

## Report a vulnerability

Report it privately through GitHub. Open the repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue, pull request or discussion about it.

Please include what you found, the steps to reproduce it, and which version or commit you tested.

## Supported versions

bulwark has no tagged release yet. Only the latest commit on `main` is supported. Once there are releases, this section will say which are.

## What is in scope

- The core, the Python package `bulwark_core` in `core/`.
- The Mindustry pack in `games/mindustry/`: the server plugin and the bridge socket it opens, which listens on the loopback address only, the Python adapter that talks to it, and the launcher that downloads the server jar and checks its SHA-256.
- The scripts and configuration in this repo that its checks and CI run.

Mindustry itself and other third-party software are out of scope. Report those to their own projects.

## What to expect

bulwark is maintained by one person, so no response time is promised. Reports are read and answered in good faith. Once a fix is merged, the reporter is credited unless they ask not to be.
