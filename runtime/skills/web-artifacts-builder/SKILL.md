---
name: web-artifacts-builder
description: Build a self-contained offline HTML artifact with React, TypeScript, Tailwind and shadcn. For simple local HTML use a single file directly.
license: Complete terms in LICENSE.txt
---

# Offline web artifacts

Use the signed Skill directory as the script root. Run `bash "$SKILL/scripts/init-artifact.sh" --check` before creating a project. The scripts use only the image's locked packages.

- If the preflight reports `offline_dependency_unavailable` in Primary, use the authorized `sandbox-job delegate` contract, selecting `skill_ids:["web-artifacts-builder"]`. The resolver selects the compatible web-browser profile. Supply the requested behavior and acceptance checks in the objective, bind actual registered inputs, declare an HTML artifact and its output disposition. Use a candidate for review or a delivery for a ready-to-publish file. Never invent input IDs or pretend the child's workspace is shared.
- If delegation is unavailable or this is already a child, stop that build and report the missing dependency and affected action. No nested delegation, network installation, external CDN or repeated identical attempts. Explain that the complete web environment is needed. Offer simpler standalone HTML only if it satisfies the request.
- For other failures keep the original code, identify the failing step and inspect the existing job before retrying. Only a real platform confirmation can authorize a gated action.

## Local build in a compatible environment

1. Allocate a temporary build location with sandbox-file. Use editable storage for source that must survive a later Turn. From a writable parent run `bash "$SKILL/scripts/init-artifact.sh" demo`. Choose a new simple project name and preserve existing work.
2. Edit the generated files under demo/src. Resolve actual asset paths and embed local assets. Check narrow screens, keyboard navigation and readable contrast.
3. From demo run `bash "$SKILL/scripts/bundle-artifact.sh"`. The result is bundle.html. Keep the document root, CSS and JavaScript inline. Open the file offline with Playwright, exercise the main interaction and check for page errors.
4. Deliver only the verified file using the platform delivery path. Use text/html for the complete document. Never publish node_modules, build intermediates or a local server URL.
