# HHOLOVE release policy

Use prereleases for routine development. Set `version` in [the integration manifest](../custom_components/hholove/manifest.json) to the tag for the push. Use the intended stable version with an incrementing beta suffix, for example `0.4.3-beta.1`, then `0.4.3-beta.2`. Only use a plain version such as `0.4.3` when the user asks to cut a stable release. After publishing that stable version, start the next development cycle at `0.4.4-beta.1` or the next agreed version.

Before any push, check that the user has specified or approved the intended tag. If the tag is missing, suggest the next appropriate tag and wait for confirmation before pushing. Use a unique manifest version for each new push to `main`.

The [Marketplace validation workflow](../.github/workflows/validate.yaml) runs HACS and Hassfest. Each push to `main` that passes both checks gets a tag and a GitHub release at the exact commit that passed. A beta is published as a GitHub prerelease. Only a newer stable release becomes GitHub's **Latest** release. GitHub Actions creates the tag from the manifest version.

Verify the workflow succeeded, the tag points to the intended commit, and the GitHub release type matches the requested version. A rerun can reuse a tag for the same commit. If a tag already points to another commit, choose a new version.

Home Assistant Marketplace users get stable updates by default. Users can opt in to beta updates with the integration's **Pre-release** switch on its Marketplace device page.
