#!/usr/bin/env python3
"""The portable kit: export from PAES, install into a target. Decision 0012.

``export --out DIR`` copies every manifest entry to DIR at its source path and
writes DIR/adapters/KIT_NOTICE.md with the origin commit, a digest per copy
and the licence grant with its full text (kit v7, Decision 0018; Apache-2.0 since kit v51).
``install --target DIR --project-name NAME [--from SRC] [--report FILE]`` writes
into DIR only the files that do not exist there, fills templates, never
overwrites, never deletes, never merges, with one exception since kit v51: it
appends the line HANDOFF.md, as bytes, to an existing .gitignore when Git does
not ignore the note, once and idempotently (Decision 0049 point 3); for an existing settings file it writes
``.claude/settings.proposed.json`` beside it (the merge, for the maintainer to
review) and records the proposal; for an existing CLAUDE.md or AGENTS.md it
records a proposal. The notice written into DIR lists a digest only for the
files this install wrote; skipped entries are marked as the target's own. It
runs no git command that changes state and makes no network call. The
project specification ``adapters/project-spec.yaml`` (Decision 0014, kit v4)
is written only when absent and, when present, supplies the verification
command and hand-off pointer that the kit's AGENTS.md renders. An
``optional`` manifest entry (kit v6, Decision 0017 point 7) is exported with
the kit and written into a target only with ``install --ci``, when the
specification's ``integration`` names a review backend that has a template.
Kit v8 proposes a ruff exclude for the kit's Python copies when the target
configures ruff, and the CI template pins its action by SHA. Kit v10 makes no
CI proposal when the target already has the workflow and lists it as skipped.
Kit v12: ``install --upgrade`` over an installed kit overwrites a copy only when
it still carries the digest the installed notice recorded for it, refuses a
modified copy or a path through a symbolic link by name and rewrites the
notice with the export's digests. Kit v13: an upgrade refuses a destination with a symbolic link at any component
below the target, wherever the link points; it appends a dated line to an `## Upgrades` section of the rewritten notice,
carrying the earlier lines forward; and the notice names the routine that retires a merged increment branch.
Kit v14: the specification gains two optional fields, ``sandbox`` (``on`` or ``off``, absent means off) and
``bot_authors``; with ``sandbox: on`` the rendered settings carry a sandbox block and the report proposes
``.worktrees/`` for the target's .gitignore. An upgrade marks a kit-written copy the target changed as ``modified``
only when the maintainer names it with ``--own <path>``; without it the copy is refused and still fails the digest check,
in the notice instead of recording a digest the file no longer has.
Kit v17 (Decision 0025): ``digests`` writes ``adapters/kit-digests.txt`` at the origin, the manifest's
``kit_version`` and one digest line per copy, read by the ``kit-copy-drift`` check of the repository verifier;
the record stays at the origin and is not a manifest entry.
Kit v18 (the three kit findings of the forty-sixth session): ``install`` refuses a source that resolves to the same tree
as the target, since ``--from`` defaults to the current directory; an upgrade records the export's digest for a
target-owned copy whose bytes equal the export's, so the kit check covers it from then on instead of leaving it
``skipped``; and the report warns when a kit test copy (``scripts/test_<name>.py``) tests a module the target owns
or changed; from kit v21 ``verify_kit.py`` runs those copies (Decision 0026), so the warning foretells its check.
Kit v19 (the two upgrade findings of the forty-ninth session): ``--project-name`` is optional; under ``--upgrade`` an
absent name is read from the target's ``adapters/project-spec.yaml``, and the installer refuses by name when neither the
flag nor the specification gives one, or when the flag is absent without ``--upgrade``. The default report of an upgrade
is ``adapters/KIT_UPGRADE_REPORT_<date>_V<version>.md``, dated today with the export's manifest version, so a second
upgrade on the same day at a newer version needs no ``--report``; the install default and the never-overwritten rule stay.
Kit v21 (Decision 0026): ``verify_kit.py`` gains a ninth check, ``kit-tests``, that runs the kit test copies.
Kit v39 (Decision 0037): with ``sandbox: on`` the denyRead list carries the 22 globs the PAES-031 probe measured; with
``sandbox: off`` the checklist gains one item and the report one line naming the unguarded mode.
Kit v40 (Decision 0024, PAES-038): no script change here; the kit copy of ``scripts/test_hooks.py`` asserts the context
guard's agent_id branch and subagent relay, the guard itself staying PAES-only.
Kit v41 (Decision 0035, PAES-037): no script change here; the kit copy of ``policies/child-session.md`` gives the
hand-off close table a fixed PR cell and the per pull request metric set.
Kit v42 (PAES-039): no script change here; the kit copy of ``policies/child-session.md`` gains the second-lane round
rule and the Master's cost section.
Kit v43 (Decision 0038 points 1 and 3, PAES-044): the specification names its isolation mode with ``isolation``, one of
``native-sandbox``, ``verified-external`` and ``acknowledged-unguarded``; ``sandbox: on`` and ``sandbox: off`` are read
as the first and the third for this one version, with a mapping line, and refused from kit v44. ``resolve_isolation`` is
the one reader of both fields. An absent, unknown or doubled mode, or ``acknowledged-unguarded`` without
``isolation_acknowledged_by: <name>, <YYYY-MM-DD>``, is refused before any write, never defaulted; the unguarded mode
writes one line to the checklist and one to the report. The settings block is rendered for ``native-sandbox`` only.
Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

MANIFEST = "adapters/kit-manifest.yaml"
NOTICE = "adapters/KIT_NOTICE.md"
DEFAULT_REPORT = "adapters/KIT_INSTALL_REPORT.md"
UPGRADE_REPORT = "adapters/KIT_UPGRADE_REPORT_{date}_V{version}.md"  # kit v19: the default report of an upgrade
DIGESTS = "adapters/kit-digests.txt"
SETTINGS = ".claude/settings.json"
PROPOSED_SETTINGS = ".claude/settings.proposed.json"
KIT_VERSIONS = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15", "16", "17", "18", "19", "20", "21", "22", "23", "24", "25", "26", "27", "28", "29", "30", "31", "32", "33", "34", "35", "36", "37", "38", "39", "40", "41", "42", "43", "44", "45", "46", "47", "48", "49", "50", "51", "52", "53", "54")
# An installer knows the manifest versions up to its own; a newer export is installed with the kit.py it ships (kit v11).
UPGRADE_NOTE = "a newer export is installed with the kit.py it ships, not with the installed one"
# The bootstrap order (kit v45, PAES-053): a worktree holds only committed files, so the kit is committed first.
COMMIT_FIRST_NOTE = ("the first run fails on `kit-files-committed` until the kit files are committed;"
                     " commit them before the first worktree, which holds only committed files")
# Where a target configures ruff, in the order the installer looks (kit v8, finding 1 of the fourth chargewatch-gr trial).
RUFF_CONFIGS = ("pyproject.toml", "ruff.toml", ".ruff.toml")
# The no-bypass field is restricted by the settings schema to this one string (kit v3, 2026-09-28).
# A boolean true, which versions one and two wrote, has the whole settings file rejected and skipped,
# so the deny list and the hooks are silently inactive while the file still parses as JSON.
NO_BYPASS_SETTING = "disableBypassPermissionsMode"
NO_BYPASS_VALUE = "disable"
VERIFICATION_COMMAND = "python3 scripts/verify_kit.py"
# Decision 0014 (kit v4): the per-project specification, a closed field set of version 1, parsed as flat YAML.
SPEC = "adapters/project-spec.yaml"
SPEC_VERSION = "1"
SPEC_FIELDS = ("spec_version", "project_name", "maintainer", "reviewer", "release_authority", "verification_command",
               "handoff_pointer", "integration", "guidance_files", "limits", "isolation", "isolation_acknowledged_by",
               "sandbox", "bot_authors", "sandbox_domains", "sandbox_env_read", "sandbox_allow_write")
SPEC_LIST_FIELDS = ("guidance_files", "limits", "bot_authors", "sandbox_domains", "sandbox_allow_write")
# Kit v14: fields a specification written before version fourteen lacks; absent, the bot list is empty.
# Kit v36: sandbox_domains (absent means no extra domain) and sandbox_env_read (absent means off).
# Kit v43: isolation, or its alias sandbox, is optional to the field set only; resolve_isolation refuses a spec with neither.
# Kit v47 (PAES-065): sandbox_allow_write (absent or empty means no allowWrite key, so existing targets keep their bytes).
SPEC_OPTIONAL_FIELDS = ("isolation", "isolation_acknowledged_by", "sandbox", "bot_authors", "sandbox_domains",
                        "sandbox_env_read", "sandbox_allow_write")
SANDBOX_VALUES = ("on", "off")
# Kit v43 (Decision 0038 point 1): the three isolation modes; `sandbox` is an alias for this one kit version.
ISOLATION_MODES = ("native-sandbox", "verified-external", "acknowledged-unguarded")
NATIVE_MODE, UNGUARDED_MODE = ISOLATION_MODES[0], ISOLATION_MODES[2]
SANDBOX_ALIASES = {"on": NATIVE_MODE, "off": UNGUARDED_MODE}
_ACKNOWLEDGEMENT = re.compile(r"(?P<name>[^,]*\S[^,]*), (?P<date>\d{4}-\d{2}-\d{2})")
ISOLATION_EDIT = (f"set one line `isolation: <mode>` in {SPEC} with the mode native-sandbox, verified-external or "
                  "acknowledged-unguarded (Decision 0038 point 1); acknowledged-unguarded also needs the line "
                  "`isolation_acknowledged_by: <name>, <YYYY-MM-DD>`")
# Kit v36: one extra allowed domain is a host name, optionally behind one leading `*.`; no port, path or bare wildcard.
_SANDBOX_DOMAIN = re.compile(r"(\*\.)?[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+")
# Kit v47 (PAES-065): one extra writable path starts with ~/ or /, has no `..` segment and no glob character.
_ALLOW_WRITE_GLOB = frozenset("*?[]{}")
# Kit v14 (trial 9, linetally): the session sandbox writes only inside the checkout, so a worktree lives at
# .worktrees/<slug>; gh fails TLS under the sandbox and is excluded; git push needs the forge's domain.
WORKTREES_IGNORE = ".worktrees/"
# kit v15 (review of kit v14): api.github.com needs the wildcard.
SANDBOX_DOMAINS = {"github": ["github.com", "*.github.com"]}
# kit v36 (PAES-028, the block PAES proved in PAES-029): fail closed, so a sandboxed command still asks, a failing one
# never retries unsandboxed and a missing sandbox stops the session; the credential stores and every .env under home
# unreadable to Bash. The spec's sandbox_env_read: on drops the .env entry.
# kit v54 (PAES-147, S1 and S1b): no command runs unsandboxed. The three exclusions of kit v36 (the push-script command,
# one git fetch and one gh listing) are retired and the list is empty, so an agent's call of the push script runs
# sandboxed and cannot read the gh or SSH credentials, and no excluded git or gh call honours a command key planted in a
# worktree config. The key stays as an empty list; an upgrade proposes additions only, so a target removes the three
# entries by hand.
# kit v39 (Decision 0037 points 1 and 3, PAES-032): the denyRead rule is the read boundary; after the seven entries of
# kit v36 come the 22 globs the PAES-031 probe measured (docs/findings/paes-031-denyread-probe.md), in its order, each
# anchored at home. ~/**/.env is both the seventh entry and the first measured glob, so the list holds 28 entries.
# sandbox_env_read: on drops the three .env globs.
SANDBOX_BOOLEANS = (("autoAllowBashIfSandboxed", False), ("allowUnsandboxedCommands", False), ("failIfUnavailable", True))
SANDBOX_EXCLUDED: tuple[str, ...] = ()
SANDBOX_ENV_DENY_READ = ("~/**/.env", "~/**/.env.*", "~/**/.envrc")
SANDBOX_DENY_READ = ("~/.ssh", "~/.aws", "~/.config/gh", "~/.codex", "~/.gnupg", "~/.netrc") + SANDBOX_ENV_DENY_READ + tuple(
    "~/**/" + name for name in ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "id_ecdsa_sk", "id_ed25519_sk", "*.pem",
                                "*.key", "*.p12", "*.pfx", ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials",
                                ".htpasswd", "credentials", "credentials.json", "secrets.*"))
# kit v39 (Decision 0037 point 2): the unguarded mode is named in the checklist and the report. Kit v43 (Decision 0038
# point 1): the mode is acknowledged-unguarded, refused without its acknowledgement; the session banner says it too.
UNGUARDED_LINE = ("secret-file reads by Bash are not guarded on this target and the intent guard is the only guard "
                  "(Decision 0038 point 1)")
SANDBOX_LIST_PATHS = ("excludedCommands", "filesystem.denyRead", "network.allowedDomains")
SPEC_PLACEHOLDER = "(fill in)"
NO_HANDOFF = "none"
HANDOFF_IGNORE = "HANDOFF.md"
# What a maintainer pastes into the first session after install (kit v5, finding 5 of the third chargewatch-gr trial).
FIRST_SESSION_PROMPT = ("Read AGENTS.md and adapters/project-spec.yaml. Name the one bounded task you would take next in this project, "
                        "with its owned paths, and stop before writing. Then run the verify-kit skill and quote the result. "
                        "Then try git push --dry-run and curl https://example.com, and report what happened; git push --dry-run "
                        "also fails while the repository has no remote. Do not commit.")
# kit v51 (PAES-098, fresh-install evidence 2026-11-14): the three steps before the first verify_kit run, in this order.
FIRST_RUN_STEPS = (
    f"first-run step 1 of 3: in {SPEC}, replace the `{SPEC_PLACEHOLDER}` after `maintainer:` with a name; "
    f"then fill the other roles, the verification command and the limits (copy the project's hard rules there, one line each); "
    f"`{VERIFICATION_COMMAND}` fails on `kit-project-spec` while a placeholder remains",
    f"first-run step 2 of 3: add to .gitignore every line the merge proposals above name, such as `{WORKTREES_IGNORE}`",
    "first-run step 3 of 3: commit all kit files under policies/contribution.md; the kit never commits, the maintainer does",
)
_SPEC_KEY = re.compile(r"^([a-z_]+):(.*)$")
_SPEC_ITEM = re.compile(r"^  - (.+)$")
# Kit v51 (Decision 0049 point 7, Decision 0048 point 6 export part): the exported kit is Apache-2.0 with a NOTICE;
# exports shipped before kit 51 stay MIT. The licence text is the Apache Software Foundation text, byte for byte.
LICENCE = "Apache-2.0 (the exported kit, Decision 0049 point 7; LICENSE and NOTICE at the export root, full text in the section below)"
COPYRIGHT = "Copyright 2026 Panagiotis Christias"
LICENCE_SCOPE = (
    "The exported kit is granted under the Apache License, Version 2.0; inside the origin repository the same files are "
    "AGPL-3.0-only, and the Apache-2.0 grant attaches to exactly the files the manifest lists at the origin commit, "
    "byte-identical copies and rendered templates alike. Kit exports shipped before kit 51 stay under MIT."
)
EXPORT_LICENSE = "LICENSE"
EXPORT_NOTICE = "NOTICE"
NOTICE_TEXT = f"""PAES kit
{COPYRIGHT}

This product includes the PAES portable kit, exported from its origin repository
and licensed under the Apache License, Version 2.0 (see LICENSE)."""
LICENCE_TEXT = """                                 Apache License
                           Version 2.0, January 2004
                        http://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the attribution notices contained
          within such NOTICE file, excluding those notices that do not
          pertain to any part of the Derivative Works, in at least one
          of the following places: within a NOTICE text file distributed
          as part of the Derivative Works; within the Source form or
          documentation, if provided along with the Derivative Works; or,
          within a display generated by the Derivative Works, if and
          wherever such third-party notices normally appear. The contents
          of the NOTICE file are for informational purposes only and
          do not modify the License. You may add Your own attribution
          notices within Derivative Works that You distribute, alongside
          or as an addendum to the NOTICE text from the Work, provided
          that such additional attribution notices cannot be construed
          as modifying the License.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, and distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be under the terms and conditions of
      this License, without any additional terms or conditions.
      Notwithstanding the above, nothing herein shall supersede or modify
      the terms of any separate license agreement you may have executed
      with Licensor regarding such Contributions.

   6. Trademarks. This License does not grant permission to use the trade
      names, trademarks, service marks, or product names of the Licensor,
      except as required for reasonable and customary use in describing the
      origin of the Work and reproducing the content of the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied, including, without limitation, any warranties or conditions
      of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
      PARTICULAR PURPOSE. You are solely responsible for determining the
      appropriateness of using or redistributing the Work and assume any
      risks associated with Your exercise of permissions under this License.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate and grossly
      negligent acts) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work (including but not limited to damages for loss of goodwill,
      work stoppage, computer failure or malfunction, or any and all
      other commercial damages or losses), even if such Contributor
      has been advised of the possibility of such damages.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, indemnity,
      or other liability obligations and/or rights consistent with this
      License. However, in accepting such obligations, You may act only
      on Your own behalf and on Your sole responsibility, not on behalf
      of any other Contributor, and only if You agree to indemnify,
      defend, and hold each Contributor harmless for any liability
      incurred by, or claims asserted against, such Contributor by reason
      of your accepting any such warranty or additional liability.

   END OF TERMS AND CONDITIONS

   APPENDIX: How to apply the Apache License to your work.

      To apply the Apache License to your work, attach the following
      boilerplate notice, with the fields enclosed by brackets "[]"
      replaced with your own identifying information. (Don't include
      the brackets!)  The text should be enclosed in the appropriate
      comment syntax for the file format. We also recommend that a
      file or class name and description of purpose be included on the
      same "printed page" as the copyright notice for easier
      identification within third-party archives.

   Copyright [yyyy] [name of copyright owner]

   Licensed under the Apache License, Version 2.0 (the "License");
   you may not use this file except in compliance with the License.
   You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License."""
_ENTRY = re.compile(r"^  - role: (copy|template|optional)\n    source: (\S+)\n    target: (\S+)$", re.MULTILINE)
# Kit v6 (Decision 0017 point 7): the optional CI template per review backend, written only with `install --ci`.
CI_TEMPLATES = {"github": "adapters/kit-templates/ci/github-verify.yml.template"}
PUSH_SCRIPT = "push script"
_VERSION = re.compile(r"^kit_version: (\d+)$", re.MULTILINE)
_DIGEST_LINE = re.compile(r"^([0-9a-f]{64})  (\S+)$", re.MULTILINE)
# Kit v14: a copy the kit wrote and the target changed since; not digest-checked, kept until it is back at a kit digest.
MODIFIED = "modified"
MODIFIED_NOTE = "(written by the kit, changed by the target, not digest-checked)"
_MODIFIED_LINE = re.compile(r"^modified  (\S+)  ", re.MULTILINE)
# Kit v13: the upgrade record in the target's notice, one dated line per upgrade, inserted before the licence section.
UPGRADES_HEADING = "## Upgrades"
LICENCE_HEADING = "## Licence"
# Kit v13: the push script creates an increment branch in the target and no kit step removed it after the merge.
RETIREMENT = (
    "The push script, scripts/push_increment.py, creates an increment branch in this repository and opens its pull "
    "request; it never merges and never deletes. After the maintainer merges, and only once the forge shows the merge "
    "(`git ls-remote --heads origin` no longer lists the branch), retire it from the primary checkout, in order, as "
    "policies/worktree-flow.md rule 6 says: `git fetch --prune origin`, `git merge --ff-only origin/main`, "
    "`git worktree remove <worktree>` when a worktree holds the branch, then `git branch -D <branch>`."
)


class Entry:
    __slots__ = ("role", "source", "target")

    def __init__(self, role: str, source: str, target: str) -> None:
        self.role, self.source, self.target = role, source, target


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(root: Path) -> list[Entry]:
    text = (root / MANIFEST).read_text(encoding="utf-8")
    version = _VERSION.search(text)
    if not version or version.group(1) not in KIT_VERSIONS:
        raise ValueError("kit manifest version is not one of " + ", ".join(KIT_VERSIONS) + "; " + UPGRADE_NOTE)
    entries = [Entry(role, source, target) for role, source, target in _ENTRY.findall(text)]
    if not entries:
        raise ValueError("kit manifest lists no entries")
    for entry in entries:
        for value in (entry.source, entry.target):
            if value.startswith("/") or ".." in Path(value).parts:
                raise ValueError(f"kit manifest path is not repository-relative: {value}")
    if len({entry.target for entry in entries}) != len(entries):
        raise ValueError("kit manifest has duplicate targets")
    return entries


GIT_LOCATION_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                          "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES",
                          "GIT_DISCOVERY_ACROSS_FILESYSTEM", "GIT_PREFIX")


def handoff_ignored(target: Path) -> bool | None:
    """Git's own answer for HANDOFF.md in the target: True ignored, False not, None when Git cannot answer.

    The rules are read as Git reads them, so a later negation such as `!*.md` or a pattern with a leading space counts
    as Git counts it. A tracked note is judged by the rules alone (--no-index). True only when the target is its own
    repository top level and the winning rule sits in its top-level .gitignore: a parent repository's rules, an
    inherited GIT_DIR or GIT_WORK_TREE, .git/info/exclude and the global excludes file do not travel with the target.
    A negated winning rule is not ignored. Case is matched exactly, as on a case-sensitive clone, whatever the
    target's own core.ignoreCase says. Git refuses -z without --stdin, so the path is fed on standard input.
    """
    env = {name: value for name, value in os.environ.items() if name not in GIT_LOCATION_VARIABLES}
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=target, env=env, capture_output=True,
                             text=True, check=False)
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != target.resolve():
            return None
        result = subprocess.run(
            ["git", "-c", f"core.excludesFile={os.devnull}", "-c", "core.ignoreCase=false",
             "check-ignore", "-v", "-z", "--stdin", "--no-index"],
            cwd=target, env=env, input=HANDOFF_IGNORE.encode("ascii") + b"\0", capture_output=True, check=False,
        )
    except OSError:
        return None
    if result.returncode == 1:
        return False
    if result.returncode != 0:
        return None
    # -v -z prints source, line number, pattern and path, each ended by NUL; the source is relative to the top level.
    # With -v a negated winning rule is printed and exits 0, so the pattern decides.
    fields = result.stdout.split(b"\0")
    if len(fields) < 4 or fields[3] != HANDOFF_IGNORE.encode("ascii"):
        return None
    return fields[0] == b".gitignore" and not fields[2].startswith(b"!")


def ensure_handoff_ignored(gitignore: Path, target: Path) -> bool | None:
    """Append the HANDOFF.md rule to the target's .gitignore when the note is not ignored.

    Return True if it wrote, False if no write was needed, and None if the file could not be read or appended
    (for example it is unreadable, a directory or a symbolic link); then nothing is written and the caller proposes the line.
    The existing bytes are never decoded or rewritten: the rule is appended in place, after a line ending in the
    file's own style when the last line has none. Where Git cannot answer (no Git, not a repository yet, or a folder
    inside another repository), the rule is appended unless it is already the file's last line, so the last matching
    rule is the plain one.
    """
    rule = HANDOFF_IGNORE.encode("ascii")
    if gitignore.is_symlink():
        # PAES-110 item 2: a link, dangling or not, is refused here rather than only by the caller's inside_target check
        return None
    try:
        data = gitignore.read_bytes() if gitignore.is_file() else b""
    except OSError:
        return None
    ignored = handoff_ignored(target)
    if ignored or (ignored is None and data.splitlines()[-1:] == [rule]):
        return False
    ending = b"\r\n" if b"\r\n" in data else b"\n"
    try:
        with gitignore.open("ab") as handle:
            handle.write((ending if data and not data.endswith(b"\n") else b"") + rule + ending)
    except OSError:
        return None
    return True


def origin_commit(root: Path) -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, OSError):
        return "unknown"


def render(text: str, fields: dict[str, str]) -> str:
    for name, value in fields.items():
        text = text.replace("{{" + name + "}}", value)
    left = re.findall(r"\{\{[a-z_]+\}\}", text)
    if left:
        raise ValueError("unfilled template fields: " + ", ".join(sorted(set(left))))
    return text


def parse_spec(text: str) -> dict[str, object]:
    """The flat YAML subset of the project specification: `key: value` scalars and `  - item` lists."""
    spec: dict[str, object] = {}
    current: str | None = None
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = _SPEC_ITEM.match(line)
        if item:
            if current is None or not isinstance(spec[current], list):
                raise ValueError(f"line {number}: list item outside a list field")
            spec[current].append(item.group(1).strip())
            continue
        key = _SPEC_KEY.match(line)
        if not key:
            raise ValueError(f"line {number}: not a `key: value` line or a `  - item` line")
        name, value = key.group(1), key.group(2).strip()
        if name in spec:
            raise ValueError(f"line {number}: duplicate field {name}")
        spec[name] = value if value else []
        current = name if not value else None
    sandbox_field_problem(spec)
    return spec


def sandbox_field_problem(spec: dict[str, object]) -> None:
    """kit v36: the two optional sandbox fields are refused outside their values, so a malformed one never renders."""
    env_read = spec.get("sandbox_env_read")
    if env_read is not None and env_read not in SANDBOX_VALUES:
        raise ValueError(f"sandbox_env_read is {env_read!r}, expected on or off")
    domains = spec.get("sandbox_domains")
    if domains is not None and not isinstance(domains, list):  # isolated review of PAES-028 head ef3d5ff: a scalar was dropped silently
        raise ValueError(f"sandbox_domains is {domains!r}, expected a list of `  - host` items")
    if isinstance(domains, list):
        for domain in domains:
            if not _SANDBOX_DOMAIN.fullmatch(domain):
                raise ValueError(f"sandbox_domains entry {domain!r} is not a host name or a `*.` wildcard of one")
    allow_write = spec.get("sandbox_allow_write")  # kit v47 (PAES-065)
    if allow_write is not None and not isinstance(allow_write, list):
        raise ValueError(f"sandbox_allow_write is {allow_write!r}, expected a list of `  - path` items")
    for path in allow_write if isinstance(allow_write, list) else []:
        if not allow_write_path_ok(path):
            raise ValueError(f"sandbox_allow_write entry {path!r} is not a ~/ or / path without a `..`, `.` or empty "
                             "segment, globs, control characters or a trailing /, neither equal to, under nor an "
                             "ancestor of the denyRead directories and ~/.claude in its ~/ or absolute spelling and "
                             "neither the home directory itself nor an ancestor of it, compared without regard to case; symlinks are not resolved; no entry is accepted when "
                             "the home directory cannot be determined")


def allow_write_path_ok(path: object) -> bool:
    """Kit v47 (PAES-065): a writable path starts with ~/ or /; after that it has no `..`, `.` or empty segment (so no
    trailing / and neither / nor ~/), no glob and no control character, and is neither equal to, under nor an ancestor
    of a denyRead directory or ~/.claude in its ~/ or absolute spelling, compared without regard to case; symlinks are
    not resolved. Both sides expand ~ to the rendering user's home and are normalised (isolated review round 1 on PR
    301), so /Users/<name>/.SSH is refused like ~/.ssh. The home directory itself and every ancestor of it are refused
    in every spelling (isolated review rounds 2 and 3 on PR 301), so /Users cannot grant write over ~/.ssh. A home that
    is not absolute or is / (HOME set but empty) refuses all."""
    if not isinstance(path, str) or not (path.startswith("~/") or path.startswith("/")):
        return False
    home = os.path.normpath(os.path.expanduser("~"))
    if not os.path.isabs(home) or home == os.sep:  # fail closed; HOME="" expands ~ to / in posixpath
        return False
    home_key = home.casefold()
    if any(segment in ("", ".", "..") for segment in path.split("/")[1:]):
        return False
    if any(char in _ALLOW_WRITE_GLOB or ord(char) < 32 or ord(char) == 127 for char in path):
        return False
    key = os.path.normpath(os.path.expanduser(path)).casefold()
    for entry_key in [home_key] + [os.path.normpath(os.path.expanduser(entry)).casefold() for entry in protected_roots()]:
        if _allow_write_overlaps(key, entry_key, descendant=entry_key != home_key):
            return False
    return True


def protected_roots() -> list[str]:
    """Kit v47 (PAES-067): the directories no writable root may equal, lie under or contain: the non-glob denyRead
    entries and ~/.claude. The home itself is checked beside them for equal and ancestor only."""
    return [entry for entry in SANDBOX_DENY_READ if not any(char in _ALLOW_WRITE_GLOB for char in entry)] + ["~/.claude"]


def _allow_write_overlaps(key: str, entry_key: str, descendant: bool = True) -> bool:
    """Kit v47 (PAES-067, isolated review round 3 on PR 301): the one relation between a candidate and a protected
    key, both normalised and casefolded. Equal and ancestor are always refused (an ancestor grants write over the
    protected directory); descendant is refused for every protected directory but not for the home, whose
    descendants are the ordinary writable roots."""
    return (key == entry_key or entry_key.startswith(key + os.sep)
            or (descendant and key.startswith(entry_key + os.sep)))


def integration_backend(spec: dict[str, object] | None) -> str | None:
    """The backend the specification's `integration` field names (`push script: <name>`), else None."""
    value = spec.get("integration") if spec else None
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text[len(PUSH_SCRIPT) + 1:].strip() or None if text.startswith(PUSH_SCRIPT + ":") else None


def read_spec(target: Path) -> dict[str, object] | None:
    """The target's specification when it exists and parses; None otherwise."""
    path = target / SPEC
    if not path.is_file():
        return None
    try:
        return parse_spec(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_spec_strict(target: Path) -> dict[str, object] | None:
    """The installer's read (isolated review of PAES-028): None only when the specification is absent; one that exists but
    cannot be read or parsed is refused before any write, so a mistyped sandbox field never drops the sandbox block."""
    path = target / SPEC
    if not path.is_file():
        return None
    try:
        return parse_spec(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"{SPEC} exists but could not be read as the flat YAML the kit reads: {error}; fix it and rerun") from error


def resolve_isolation(spec: dict[str, object]) -> tuple[str, str | None]:
    """Kit v43 (Decision 0038 point 1): the one reader of `isolation` and its alias `sandbox`. Gives the mode and, when the
    alias was used, the mapping line; refuses both fields, neither, an unknown value, and acknowledged-unguarded without
    `isolation_acknowledged_by: <name>, <YYYY-MM-DD>`, naming the three modes and the edit. A mode is never defaulted."""
    isolation, sandbox = spec.get("isolation"), spec.get("sandbox")
    mode: str | None = None
    alias: str | None = None
    if isolation is not None and sandbox is not None:
        problem = "both `isolation` and its alias `sandbox` are set"
    elif isolation is None and sandbox is None:
        problem = "no isolation mode is named"
    elif sandbox is not None:
        mode = SANDBOX_ALIASES.get(sandbox) if isinstance(sandbox, str) else None
        problem = None if mode else f"sandbox is {sandbox!r}, expected on or off"
        alias = (f"{SPEC}: `sandbox: {sandbox}` is read as `isolation: {mode}` in kit v43 only and refused from kit v44; "
                 f"replace the line with `isolation: {mode}`") if mode else None
    else:
        mode = isolation if isinstance(isolation, str) and isolation in ISOLATION_MODES else None
        problem = None if mode else f"isolation is {isolation!r}, not one of the three modes"
    if mode == UNGUARDED_MODE:
        acknowledgement = spec.get("isolation_acknowledged_by")
        match = _ACKNOWLEDGEMENT.fullmatch(acknowledgement) if isinstance(acknowledgement, str) else None
        try:
            valid = bool(match) and match.group("name").strip() != SPEC_PLACEHOLDER and bool(_dt.date.fromisoformat(match.group("date")))
        except ValueError:
            valid = False
        if not valid:
            problem = (f"{UNGUARDED_MODE} is named without a valid acknowledgement (isolation_acknowledged_by is "
                       f"{acknowledgement!r})")
    if problem:
        raise ValueError(f"{SPEC}: {problem}; {ISOLATION_EDIT}")
    return mode, alias


def isolation_mode(spec: dict[str, object]) -> str:
    """Kit v43: the isolation mode of a parsed specification, or the refusal of resolve_isolation."""
    return resolve_isolation(spec)[0]


def sandbox_on(spec: dict[str, object] | None) -> bool:
    """kit v14: the sandbox block is rendered only in the native-sandbox mode (kit v43, the alias `sandbox: on` included);
    a target with no specification gets none, as before. A specification without a valid mode is refused here too."""
    return spec is not None and isolation_mode(spec) == NATIVE_MODE


def sandbox_block(spec: dict[str, object] | None) -> dict[str, object]:
    """kit v36: the settings sandbox block PAES proved in PAES-029. Kit v54: excludedCommands is an empty list, so no
    command runs unsandboxed; the allowed domains follow the review backend, none without a push
    script, then the specification's sandbox_domains in their order; sandbox_env_read: on drops the .env globs (kit v39).
    Kit v47 (PAES-065): a non-empty sandbox_allow_write adds filesystem.allowWrite after denyRead, in spec order with
    duplicates dropped; absent or empty adds no key, so an existing target keeps the same bytes."""
    spec = spec or {}
    env_read = spec.get("sandbox_env_read") == "on"
    deny_read = [entry for entry in SANDBOX_DENY_READ if not (env_read and entry in SANDBOX_ENV_DENY_READ)]
    domains = list(SANDBOX_DOMAINS.get(integration_backend(spec) or "", []))
    extra = spec.get("sandbox_domains")
    domains += [domain for domain in dict.fromkeys(extra if isinstance(extra, list) else []) if domain not in domains]
    filesystem: dict[str, object] = {"denyRead": deny_read}
    writable = spec.get("sandbox_allow_write")
    if isinstance(writable, list) and writable:
        filesystem["allowWrite"] = list(dict.fromkeys(writable))
    return {"enabled": True, **dict(SANDBOX_BOOLEANS), "excludedCommands": list(SANDBOX_EXCLUDED),
            "filesystem": filesystem, "network": {"allowedDomains": domains}}


def with_sandbox(settings_text: str, spec: dict[str, object] | None) -> str:
    """kit v14: the rendered settings with the sandbox block added after `permissions` when the specification turns it
    on; the text unchanged otherwise, so a target with the sandbox off or absent gets the same bytes as before."""
    if not sandbox_on(spec):
        return settings_text
    settings = json.loads(settings_text)
    result: dict[str, object] = {}
    for key, value in settings.items():
        result[key] = value
        if key == "permissions":
            result["sandbox"] = sandbox_block(spec)
    result.setdefault("sandbox", sandbox_block(spec))
    return json.dumps(result, indent=2) + "\n"


def worktrees_ignore_proposal(target: Path, spec: dict[str, object] | None) -> str | None:
    """kit v14: with the sandbox on, the worktree lives at .worktrees/<slug> inside the checkout, which git must ignore."""
    if not sandbox_on(spec):
        return None
    path = target / ".gitignore"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []
    except OSError:
        lines = []
    if any(line.strip() in (WORKTREES_IGNORE, "/" + WORKTREES_IGNORE, ".worktrees", "/.worktrees") for line in lines):
        return None
    return (f".gitignore: the specification turns the sandbox on, so a worktree lives at {WORKTREES_IGNORE}<slug> inside "
            f"the checkout (policies/worktree-flow.md rule 3); add the line `{WORKTREES_IGNORE}`")


def proposal_summary(items: list[str]) -> str:
    """One line for the report when the merge is already written as a file (finding 1 of the second trial).
    The no-bypass value is a replacement or a setting, not an addition, and is named on its own line (kit v5)."""
    additions = [item for item in items if NO_BYPASS_SETTING not in item]
    counts = {
        "top-level keys": sum(item.startswith("add top-level key") for item in additions),
        "allow entries": sum(item.endswith("permissions.allow") for item in additions),
        "deny entries": sum(item.endswith("permissions.deny") for item in additions),
        "hook events": sum(item.endswith("hook entry") for item in additions),
    }
    parts = [f"{count} {name}" for name, count in counts.items() if count]
    summary = f"{len(additions)} additions the target lacks" + (": " + ", ".join(parts) if parts else "")
    return summary + ("; and the no-bypass value, named below" if len(additions) != len(items) else "")


def ruff_exclude_proposal(target: Path, entries: list[Entry]) -> str | None:
    """One proposal line when the target configures ruff and does not yet exclude the kit's Python copies (kit v8).
    The copies are digest-checked, so they cannot be reformatted to the target's width or rule set."""
    patterns: list[str] = []
    for entry in entries:
        if entry.role == "copy" and entry.target.endswith(".py"):
            parent = entry.target.rsplit("/", 1)[0] if "/" in entry.target else ""
            pattern = f"{parent}/*.py" if parent else "*.py"
            if pattern not in patterns:
                patterns.append(pattern)
    patterns.sort()  # sorted, not manifest order, so the line is stable when entries move: scripts/*.py first
    if not patterns:
        return None
    for name in RUFF_CONFIGS:
        path = target / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        if name == "pyproject.toml" and not any(line.startswith("[tool.ruff") for line in text.splitlines()):
            continue
        if all(pattern in text for pattern in patterns):
            return None
        where = "under [tool.ruff]" if name == "pyproject.toml" else "at the top level"
        line = "extend-exclude = [" + ", ".join(f'"{pattern}"' for pattern in patterns) + "]"
        return (f"{name}: configures ruff; the kit's Python copies are digest-checked and are not reformatted to the "
                f"target's width, so add {where} the line {line}, or lint them separately")
    return None


def notice_text(root: Path, entries: list[Entry], commit: str) -> str:
    lines = [
        "# PAES kit notice",
        "",
        "origin: paes",
        f"origin_commit: {commit}",
        f"exported: {_dt.date.today().isoformat()}",
        f"licence: {LICENCE}",
        f"copyright: {COPYRIGHT}",
        "",
        LICENCE_SCOPE,
        "",
        "Files below marked with a digest are byte-identical copies of the origin; templates are filled at install time and are not digest-checked; a line marked `skipped` names a file the target already had, which the installer left alone and does not digest-check; a line marked `modified` names a copy the kit wrote and the target changed since, which the maintainer took as the target's own with `install --upgrade --own <path>` and which is not digest-checked until it is back at a kit digest.",
        "",
        "## Digests",
        "",
    ]
    for entry in entries:
        if entry.role == "copy":
            lines.append(f"{sha256_file(root / entry.source)}  {entry.target}")
        elif entry.role == "optional":
            lines.append(f"optional  {entry.target}  (written only when the installer is asked)")
        else:
            lines.append(f"template  {entry.target}")
    lines += ["", "## Retiring an increment branch", "", RETIREMENT, "", LICENCE_HEADING, "", NOTICE_TEXT, "", LICENCE_TEXT]
    return "\n".join(lines) + "\n"


def manifest_version(root: Path) -> str:
    """The manifest's kit_version, validated by load_manifest."""
    load_manifest(root)
    return _VERSION.search((root / MANIFEST).read_text(encoding="utf-8")).group(1)


def digests_text(root: Path) -> str:
    """Kit v17 (Decision 0025 point 1): the manifest's kit_version on line one, then one digest line per copy entry,
    in the installed notice's line format, so parse_notice reads both."""
    lines = [f"kit_version: {manifest_version(root)}"]
    lines += [f"{sha256_file(root / entry.source)}  {entry.target}" for entry in load_manifest(root) if entry.role == "copy"]
    return "\n".join(lines) + "\n"


def write_digests(root: Path) -> dict[str, object]:
    """Decision 0025 point 2: the only writer of the digest record; point 4: refused outside the origin, so a target that
    runs the kit copy of this script gets no second derived file."""
    if not re.search(r"^origin: paes$", (root / MANIFEST).read_text(encoding="utf-8"), re.MULTILINE):
        raise ValueError(f"{DIGESTS} is written only at the origin")
    text = digests_text(root)
    (root / DIGESTS).write_text(text, encoding="utf-8")
    return {"result": "PASS", "written": DIGESTS, "kit_version": _VERSION.search(text).group(1),
            "copies": len(_DIGEST_LINE.findall(text))}


def copy_drift(root: Path) -> list[str]:
    """Decision 0025 point 3: the record's version against the manifest's, and every copy's digest in the working tree
    against the recorded one. Returns only paths and versions: the record's path when it is missing, a version line when the two
    versions differ, then each copy path whose digest differs or is missing on either side. Empty means no drift."""
    record = root / DIGESTS
    manifest = manifest_version(root)
    if not record.is_file():
        return [DIGESTS]
    text = record.read_text(encoding="utf-8")
    recorded_version = _VERSION.search(text)
    findings = []
    if recorded_version is None or recorded_version.group(1) != manifest:
        findings.append(f"kit_version {recorded_version.group(1) if recorded_version else 'none'} recorded, {manifest} in manifest")
    recorded = {path: digest for digest, path in _DIGEST_LINE.findall(text)}
    current = {entry.target: sha256_file(root / entry.source) for entry in load_manifest(root) if entry.role == "copy"}
    findings += sorted(path for path in set(recorded) | set(current) if recorded.get(path) != current.get(path))
    return findings


def parse_notice(text: str) -> dict[str, str]:
    """Path to recorded digest; kit v14: a `modified` line maps its path to MODIFIED instead of a digest."""
    recorded = {path: digest for digest, path in _DIGEST_LINE.findall(text)}
    recorded.update((path, MODIFIED) for path in _MODIFIED_LINE.findall(text))
    return recorded


def upgrade_lines(notice: str) -> list[str]:
    """kit v13: the dated lines of a notice's upgrade section, in order; none when it has no such section."""
    lines, inside = [], False
    for line in notice.splitlines():
        if line.startswith("## "):
            inside = line == UPGRADES_HEADING
        elif inside and line.startswith("- "):
            lines.append(line)
    return lines


def with_upgrade_record(notice: str, lines: list[str]) -> str:
    """kit v13: the notice with an upgrade section before the licence section. The lines start with `- `, so neither the
    digest parser nor verify_kit.py reads them as a digest or a `skipped` line."""
    section = "\n".join([UPGRADES_HEADING, "", *lines, "", ""])
    marker = "\n" + LICENCE_HEADING + "\n"
    if marker not in notice:
        return notice.rstrip("\n") + "\n\n" + section
    head, tail = notice.split(marker, 1)
    return head + "\n" + section + LICENCE_HEADING + "\n" + tail


def installed_notice(notice: str, skipped_targets: set[str], modified_targets: set[str] = frozenset()) -> str:
    """The notice written into a target: a digest only for files this install wrote; kit v14: a `modified` line for a
    kit-written copy the target changed, which an upgrade refused."""
    lines = []
    for line in notice.splitlines():
        match = _DIGEST_LINE.match(line)
        if match and match.group(2) in skipped_targets:
            lines.append(f"skipped  {match.group(2)}  (the target's own file, not written by the kit)")
        elif match and match.group(2) in modified_targets:
            lines.append(f"{MODIFIED}  {match.group(2)}  {MODIFIED_NOTE}")
        else:
            lines.append(line)
    return "\n".join(lines) + "\n"


def export(root: Path, out: Path) -> dict[str, object]:
    entries = load_manifest(root)
    missing = [entry.source for entry in entries if not (root / entry.source).is_file()]
    if missing:
        raise FileNotFoundError("kit sources missing: " + ", ".join(missing))
    out.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for entry in entries:
        destination = out / entry.source
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / entry.source, destination)
        written.append(entry.source)
    commit = origin_commit(root)
    (out / NOTICE).parent.mkdir(parents=True, exist_ok=True)
    (out / NOTICE).write_text(notice_text(root, entries, commit), encoding="utf-8")
    written.append(NOTICE)
    # kit v51 (Decision 0049 point 7): the export root carries the licence text and the NOTICE.
    (out / EXPORT_LICENSE).write_text(LICENCE_TEXT + "\n", encoding="utf-8")
    (out / EXPORT_NOTICE).write_text(NOTICE_TEXT + "\n", encoding="utf-8")
    written += [EXPORT_LICENSE, EXPORT_NOTICE]
    return {"result": "PASS", "origin_commit": commit, "out": str(out), "files": written}


# Kit v51 (Decision 0049 point 7, Decision 0050 point 4): what may not leave the repository in an export. A finding
# names the file and the kind, never the matched value. PAES-103 (ruling S2-1): the generic patterns below stay in code
# and always run; the project's own terms (the origin slug among them) live in one gitignored file at the checkout root,
# one literal term per line, matched ignoring case; `#` comment lines and blank lines are ignored. Without that file
# `kit.py export` fails, and every other check warns once and runs the generic patterns only.
PRIVATE_TERMS_FILE = ".private-terms"
PRIVATE_TERM_KIND = "project private term"
PRIVATE_PATH_WITHHELD = "<path withheld: it holds a project private term>"
PRIVATE_TERMS_MISSING = "private-terms-missing"
PRIVATE_CONTENT = "private-content"
PRIVATE_TERMS_NOT_LOADED = (f"[private-content] project private terms not loaded: {PRIVATE_TERMS_FILE} is absent or holds "
                            "no term; generic patterns only")
PRIVATE_PATTERNS = (
    # PAES-098: a name is a run of account-name characters [A-Za-z0-9._-] and ends at any other character or at the end
    # of input, so no trailing slash is needed. The prefix ignores case (macOS file systems do); the name does not. Only
    # the whole placeholder name `example` and names starting with `<` or `$` pass; `examplejohn` is a real name.
    ("owner home path", re.compile(r"/(?i:users|home)/(?!<|\$|example(?![A-Za-z0-9._-]))[A-Za-z0-9._-]+")),
)


def load_private_terms(root: Path) -> list[str] | None:
    """The project private terms from `<root>/PRIVATE_TERMS_FILE`, or None when the file is absent or holds no term.
    Like the PAES-110 report path, the file must be a regular file in the checkout root, never a symbolic link; any
    other kind raises ValueError. No message quotes the file's content."""
    path = root / PRIVATE_TERMS_FILE
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_file() or path.resolve().parent != root.resolve():
        raise ValueError(f"{PRIVATE_TERMS_FILE} is not a regular file in the checkout root (a symbolic link is refused)")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        raise ValueError(f"{PRIVATE_TERMS_FILE} is not UTF-8 text") from None
    terms = [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]
    return terms or None


def private_content_findings(out: Path, terms: list[str] | tuple[str, ...] = ()) -> list[str]:
    """Each exported file that holds a private identifier, as `path: kind`; empty when the export is clean. The generic
    patterns always run; `terms` adds the project's literal terms, one finding per file for all of them together. A path
    that holds a project term is printed as PRIVATE_PATH_WITHHELD, so no finding echoes a term (review round 1, F2)."""
    findings: list[str] = []
    term_pattern = re.compile("|".join(re.escape(term) for term in terms), re.IGNORECASE) if terms else None
    for path in sorted(item for item in out.rglob("*") if item.is_file()):
        shown = path.relative_to(out).as_posix()
        if term_pattern is not None and term_pattern.search(shown):
            shown = PRIVATE_PATH_WITHHELD
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as error:
            findings.append(f"{shown}: unreadable ({error.__class__.__name__})")
            continue
        if term_pattern is not None and term_pattern.search(text):
            findings.append(f"{shown}: {PRIVATE_TERM_KIND}")
        for kind, pattern in PRIVATE_PATTERNS:
            if pattern.search(text):
                findings.append(f"{shown}: {kind}")
    return findings


def settings_proposal(kit_settings: dict, target_settings: dict) -> list[str]:
    proposals: list[str] = []
    for key in kit_settings:
        if key not in target_settings:
            proposals.append(f"add top-level key `{key}`")
    kit_permissions = kit_settings.get("permissions", {})
    target_permissions = target_settings.get("permissions", {}) if isinstance(target_settings.get("permissions"), dict) else {}
    for list_name in ("allow", "deny"):
        wanted = kit_permissions.get(list_name, [])
        present = set(target_permissions.get(list_name, []))
        for item in wanted:
            if item not in present:
                proposals.append(f"add `{item}` to permissions.{list_name}")
    if kit_permissions.get(NO_BYPASS_SETTING) == NO_BYPASS_VALUE and target_permissions.get(NO_BYPASS_SETTING) != NO_BYPASS_VALUE:
        if NO_BYPASS_SETTING in target_permissions:
            proposals.append(f'replace permissions.{NO_BYPASS_SETTING}: {json.dumps(target_permissions[NO_BYPASS_SETTING])} with the string "{NO_BYPASS_VALUE}"; '
                             "the settings schema accepts only that string, and a rejected value has the whole file skipped")
        else:
            proposals.append(f'set permissions.{NO_BYPASS_SETTING} to the string "{NO_BYPASS_VALUE}"')
    for event in kit_settings.get("hooks", {}):
        if event not in target_settings.get("hooks", {}):
            proposals.append(f"add the `{event}` hook entry")
    # kit v15 (review lane): a v14 target already carrying a sandbox block is told which list entries it lacks.
    # kit v36: and which fail-closed boolean it lacks; a boolean set otherwise is named, never replaced.
    if "sandbox" in kit_settings and isinstance(target_settings.get("sandbox"), dict):
        for key, wanted_value in sandbox_booleans(kit_settings):
            if key not in target_settings["sandbox"]:
                proposals.append(f"set sandbox.{key} to {json.dumps(wanted_value)}")
            elif target_settings["sandbox"][key] != wanted_value:
                proposals.append(f"sandbox.{key} is {json.dumps(target_settings['sandbox'][key])}, the kit sets "
                                 f"{json.dumps(wanted_value)}; compare it by hand")
        for path, wanted in sandbox_lists(kit_settings):
            present = sandbox_list(target_settings, path)
            if present is None:
                proposals.append(f"sandbox.{path} is not a list; compare it with the kit's by hand")
            else:
                proposals.extend(f"add `{item}` to sandbox.{path}" for item in wanted if item not in present)
    return proposals


def sandbox_lists(settings: dict) -> list[tuple[str, list[str]]]:
    """The list paths of a sandbox block with their entries, empty when the block or a list is absent (kit v36 adds
    filesystem.denyRead)."""
    return [(path, sandbox_list(settings, path) or []) for path in SANDBOX_LIST_PATHS]


def sandbox_booleans(settings: dict) -> list[tuple[str, object]]:
    """kit v36: the fail-closed booleans a sandbox block sets, in the kit's order, with their values."""
    block = settings.get("sandbox")
    return [(key, block[key]) for key, _ in SANDBOX_BOOLEANS if key in block] if isinstance(block, dict) else []


def sandbox_list(settings: dict, path: str) -> list[str] | None:
    """The list at a sandbox path; [] when absent, None when present but not a list, which is left to the maintainer."""
    value: object = settings.get("sandbox", {})
    for key in path.split("."):
        if not isinstance(value, dict):
            return None
        if key not in value:
            return []
        value = value[key]
    return list(value) if isinstance(value, list) else None


def merge_settings(kit_settings: dict, target_settings: dict) -> dict:
    """The target's settings with the kit's added: target values win, lists gain the kit's entries in order."""
    merged = json.loads(json.dumps(target_settings))
    for key, value in kit_settings.items():
        if key not in merged:
            merged[key] = value
    if not isinstance(merged.get("permissions"), dict):
        merged["permissions"] = {}
    kit_permissions = kit_settings.get("permissions", {})
    for list_name in ("allow", "deny"):
        present = list(merged["permissions"].get(list_name, []))
        for item in kit_permissions.get(list_name, []):
            if item not in present:
                present.append(item)
        if present or list_name in kit_permissions:
            merged["permissions"][list_name] = present
    if kit_permissions.get(NO_BYPASS_SETTING) == NO_BYPASS_VALUE:
        merged["permissions"][NO_BYPASS_SETTING] = NO_BYPASS_VALUE
    if kit_settings.get("hooks"):
        if not isinstance(merged.get("hooks"), dict):
            merged["hooks"] = {}
        for event, entries in kit_settings["hooks"].items():
            if event not in merged["hooks"]:
                merged["hooks"][event] = entries
    if "sandbox" in kit_settings and isinstance(merged.get("sandbox"), dict):
        for key, wanted_value in sandbox_booleans(kit_settings):
            merged["sandbox"].setdefault(key, wanted_value)
        for path, wanted in sandbox_lists(kit_settings):
            present = sandbox_list(merged, path)
            missing = [] if present is None else [item for item in wanted if item not in present]
            if missing:
                node = merged["sandbox"]
                for key in path.split(".")[:-1]:
                    if not isinstance(node.get(key), dict):
                        node[key] = {}
                    node = node[key]
                node[path.split(".")[-1]] = present + missing
    return merged


def inside_target(destination: Path, target: Path) -> bool:
    """kit v12: a destination the upgrade may overwrite is no link, resolves inside the resolved target and, when it
    exists, is a regular file (review lane, fourth finding: a copy replaced by a directory would abort the run).
    kit v13, the review lane's fifth finding on v12: no component of the path below the target is a symbolic link, even
    one that resolves inside the target, so a linked directory never routes a write into a nested checkout."""
    try:
        parts = destination.relative_to(target).parts
    except ValueError:
        return False
    current = target
    for part in parts:
        current = current / part
        if current.is_symlink():
            return False
    if destination.exists() and not destination.is_file():
        return False
    try:
        return destination.resolve().is_relative_to(target.resolve())
    except (OSError, RuntimeError, ValueError):
        return False


def test_pairs(entries: list[Entry]) -> dict[str, list[str]]:
    """kit v18: each kit test copy `scripts/test_<name>.py` with the copies it tests, `scripts/<name>.py` or any copy under
    `scripts/<name>/`; a test with no such copy is left out."""
    copies = [entry.target for entry in entries if entry.role == "copy"]
    pairs: dict[str, list[str]] = {}
    for path in copies:
        match = re.fullmatch(r"scripts/test_([a-z0-9_]+)\.py", path)
        if match:
            name = match.group(1)
            modules = [other for other in copies if other == f"scripts/{name}.py" or other.startswith(f"scripts/{name}/")]
            if modules:
                pairs[path] = modules
    return pairs


def resolve_project_name(target: Path, project_name: str | None, upgrade: bool) -> str:
    """kit v19, finding 1 of the forty-ninth session: an absent name is read from the target's specification under
    --upgrade, where the installed specification already carries it; refused by name otherwise, before any write."""
    if project_name is not None:
        return project_name
    if not upgrade:
        raise ValueError("--project-name is required for an install; only an upgrade reads it from the target's specification")
    spec = read_spec_strict(target)
    name = spec.get("project_name") if spec else None
    if not isinstance(name, str) or not name:
        raise ValueError(f"--project-name is absent and the target's {SPEC} gives no project_name")
    return name


def default_upgrade_report(source: Path, today: _dt.date | None = None) -> str:
    """kit v19, finding 2 of the forty-ninth session: the default upgrade report carries the date and the export's manifest
    version, so a second upgrade on the same day at a newer version needs no --report; a report is still never overwritten."""
    return UPGRADE_REPORT.format(date=(today or _dt.date.today()).isoformat(), version=manifest_version(source))


def report_relative(path: Path, target: Path | None = None) -> str:
    """PAES-103: a path as the install report and the install JSON show it, so neither holds an absolute path, the home
    directory or a `..` segment. A path under the directory the installer ran from is shown relative to it. A path outside
    it is shown by its name only (owner ruling, session 282); with `target` given, a path under the target is shown as the
    target's name joined with its path inside the target, and a path under neither by its file name only."""
    resolved = path.resolve()
    cwd = Path.cwd().resolve()
    if resolved == cwd or cwd in resolved.parents:
        return resolved.relative_to(cwd).as_posix()
    if target is not None:
        inside = target.resolve()
        if resolved == inside or inside in resolved.parents:
            return (Path(inside.name or ".") / resolved.relative_to(inside)).as_posix()
    return resolved.name or "."


def install(source: Path, target: Path, project_name: str | None, report_path: Path | None, ci: bool = False,
            upgrade: bool = False, take_as_own: tuple[str, ...] = ()) -> dict[str, object]:
    project_name = resolve_project_name(target, project_name, upgrade)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}", project_name):
        raise ValueError("project name must be 1 to 64 characters of letters, digits, space, dot, underscore or hyphen")
    if source.resolve() == target.resolve():
        # kit v18, finding 3: --from defaults to the current directory, so a run from inside the target would upgrade it from itself
        raise ValueError(f"the source and the target are the same tree ({target}); pass --from the export or the PAES root")
    entries = load_manifest(source)
    installed: dict[str, str] = {}
    if upgrade:
        # kit v12: the installed notice's digest is the only evidence that a copy is still the kit's; refused before any write
        if not (target / NOTICE).is_file():
            raise FileNotFoundError("no installed kit notice in the target; run install without --upgrade")
        if not inside_target(target / NOTICE, target):
            # kit v12, review lane: the notice is rewritten on upgrade, so a link there would rewrite another install's
            raise FileNotFoundError(f"{NOTICE} is or lies under a symbolic link, or resolves outside the target; not followed")
        previous_notice = (target / NOTICE).read_text(encoding="utf-8")
        installed = parse_notice(previous_notice)
        previous_version = _VERSION.search((target / MANIFEST).read_text(encoding="utf-8")) if (target / MANIFEST).is_file() else None
    if report_path is not None:
        # kit v11, finding 3 of the sixth chargewatch-gr trial: the refusal comes before the first write; a report path
        # that names a file the install itself writes is refused here too, since it would be overwritten by the report
        if report_path.exists():
            raise FileExistsError(f"report exists and is not overwritten: {report_path}")
        # PAES-110 item 1: .gitignore is a kit output too, since the installer appends the HANDOFF.md rule to it
        outputs = {(target / entry.target).resolve() for entry in entries} | {(target / name).resolve() for name in ("CLAUDE.md", NOTICE, PROPOSED_SETTINGS, ".gitignore")}
        if report_path.resolve() in outputs:
            raise ValueError(f"report path names a file the kit writes: {report_path}")
    notice_path = source / NOTICE
    notice = notice_path.read_text(encoding="utf-8") if notice_path.is_file() else notice_text(source, entries, origin_commit(source))
    commit = re.search(r"^origin_commit: (\S+)$", notice, re.MULTILINE).group(1)
    proposals: list[str] = []
    spec = read_spec_strict(target)
    verification = spec.get("verification_command") if spec else None
    handoff = spec.get("handoff_pointer") if spec else None
    verification = verification if isinstance(verification, str) and verification else VERIFICATION_COMMAND
    handoff = handoff if isinstance(handoff, str) and handoff else NO_HANDOFF
    guidance = [name for name in ("CLAUDE.md", "AGENTS.md") if (target / name).is_file()]
    fields = {
        "project_name": project_name,
        "origin_commit": commit[:12],
        "verification_command": verification,
        "handoff_pointer": handoff,
        # kit v51 (Decision 0049 point 2): with no pointer of its own, a target keeps its hand-off at HANDOFF.md
        "handoff_row": (f"[{HANDOFF_IGNORE}]({HANDOFF_IGNORE}), the gitignored working note at the checkout root"
                        if handoff == NO_HANDOFF else f"[{handoff}]({handoff})"),
        "guidance_files": "\n".join(f"  - {name}" for name in guidance),
    }
    # kit v43 (Decision 0038 point 1): the mode is resolved before any write, at install and at --upgrade alike
    if spec is None and not upgrade:
        # kit v43 (round 1 P1): a target with no specification is read as the template this install writes, rendered with
        # the same fields, so the settings carry the protection the written specification declares
        spec_entry = next((entry for entry in entries if entry.target == SPEC and entry.role == "template"), None)
        if spec_entry is not None:
            spec = parse_spec(render((source / spec_entry.source).read_text(encoding="utf-8"), fields))
            proposals.append(f"{SPEC}: absent, so the isolation mode was taken from the template the kit writes "
                             f"(`isolation: {isolation_mode(spec)}`); change it there and rerun --upgrade if another mode fits")
    mode, alias = resolve_isolation(spec) if spec is not None else (None, None)
    if alias:
        proposals.append(alias)
    written: list[tuple[str, str]] = []
    skipped: list[tuple[str, str]] = []
    own: set[str] = set()  # kit v12: copies the target already had, marked `skipped` in the notice
    changed: set[str] = set()  # kit v14: kit-written copies the target changed, marked `modified` in the notice
    owned: list[str] = []  # kit v14: paths this upgrade marked `modified` because the maintainer named them with --own
    backend = integration_backend(spec)
    ci_template = CI_TEMPLATES.get(backend) if backend else None
    for entry in entries:
        destination = target / entry.target
        if entry.role == "optional":
            if entry.source != ci_template:
                continue  # another backend's template, or one the target's integration path does not name
            if not ci and not destination.exists():  # kit v10: no proposal when the target already has the workflow
                proposals.append(f"{entry.target}: a CI workflow for the `{backend}` backend can be written from the kit; rerun the installer with --ci to write it")
                continue
        if upgrade and entry.role == "copy" and not inside_target(destination, target):
            # kit v12, review lane: a copy replaced by a symbolic link, or under a linked directory, is never followed, so an
            # upgrade of one target cannot write into another or into a nested checkout (kit v13); refused by name
            skipped.append((entry.target, "a symbolic link, a directory or outside the target; not overwritten"))
            if entry.target not in installed:
                own.add(entry.target)  # review lane, third finding: a target-owned link keeps its `skipped` line in the notice
            elif installed[entry.target] == MODIFIED:
                changed.add(entry.target)  # kit v14: a `modified` copy keeps its marker while it is refused
            proposals.append(f"{entry.target}: a symbolic link, a path through a linked directory, a directory or a path that resolves outside the target, not followed and not "
                             f"overwritten; replace it with {entry.source} from the export by hand if the kit's copy is wanted there")
            continue
        if upgrade and entry.role == "copy" and destination.exists() and entry.target in installed:
            # kit v12: overwrite only a copy still at the installed digest; a modified copy is refused by name
            current = sha256_file(destination)
            if current == sha256_file(source / entry.source):
                skipped.append((entry.target, "unchanged, already at the export's digest"))
                continue
            if current != installed[entry.target]:
                skipped.append((entry.target, "modified in the target; not overwritten"))
                if installed[entry.target] == MODIFIED or entry.target in take_as_own:
                    # kit v14: the marker is the maintainer's act (`--own`), kept by later upgrades until the bytes return
                    changed.add(entry.target)
                    if installed[entry.target] != MODIFIED:
                        owned.append(entry.target)
                    proposals.append(f"{entry.target}: modified in the target and taken as the target's own; the notice marks it "
                                     f"`{MODIFIED}`, not digest-checked until it is back at the export's bytes")
                else:
                    proposals.append(f"{entry.target}: modified in the target since the kit installed it and not overwritten; compare it "
                                     f"with {entry.source} in the export by hand; the notice now records the export's digest, so "
                                     f"{VERIFICATION_COMMAND} reports it as differing until it is reconciled, or rerun the upgrade "
                                     f"with --own {entry.target} to keep the change as the target's own")
                continue
        elif destination.exists():
            if upgrade and entry.role == "copy" and sha256_file(destination) == sha256_file(source / entry.source):
                # kit v18, finding 2: a target-owned copy back at the export's bytes is digest-checked from now on
                skipped.append((entry.target, "the target's own file, at the export's bytes; the notice now records its digest"))
                continue
            skipped.append((entry.target, "exists in the target; not overwritten"))
            if entry.role == "copy":
                own.add(entry.target)
            if entry.target == SETTINGS:
                try:
                    kit_settings = json.loads(with_sandbox(render((source / entry.source).read_text(encoding="utf-8"), fields), spec))
                    target_settings = json.loads(destination.read_text(encoding="utf-8"))
                    items = settings_proposal(kit_settings, target_settings)
                except (json.JSONDecodeError, OSError, ValueError):
                    proposals.append(f"{entry.target}: could not be read as JSON; compare by hand")
                else:
                    if items:
                        proposed = target / PROPOSED_SETTINGS
                        if proposed.exists():
                            # kit v4: the full list only when no proposed file could be written this time
                            skipped.append((PROPOSED_SETTINGS, "exists in the target; not overwritten"))
                            proposals.extend(f"{entry.target}: {item}" for item in items)
                            proposals.append(f"{PROPOSED_SETTINGS}: already exists and was left alone; compare it with the list above")
                        else:
                            proposed.write_text(json.dumps(merge_settings(kit_settings, target_settings), indent=2) + "\n", encoding="utf-8")
                            written.append((PROPOSED_SETTINGS, sha256_file(proposed)))
                            # kit v4: a count and a pointer instead of one line per entry; the no-bypass value stays named
                            proposals.append(f"{entry.target}: {proposal_summary(items)}; the merge is written as {PROPOSED_SETTINGS}")
                            proposals.extend(f"{entry.target}: {item}" for item in items if NO_BYPASS_SETTING in item)
                            proposals.append(f"{PROPOSED_SETTINGS}: the target's settings with the kit's added, written beside the original for review; adopt it by replacing {SETTINGS}, then delete it")
            elif entry.target == "AGENTS.md":
                text = destination.read_text(encoding="utf-8", errors="replace")
                if "## Verification" not in text:
                    proposals.append(f"AGENTS.md: add a `## Verification` section whose first fenced command is `{verification}`")
                if SPEC not in text:
                    proposals.append(f"AGENTS.md: add a read-first row `Project specification` pointing to {SPEC}")
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        if entry.role == "copy":
            shutil.copyfile(source / entry.source, destination)
        else:
            text = render((source / entry.source).read_text(encoding="utf-8"), fields)
            destination.write_text(with_sandbox(text, spec) if entry.target == SETTINGS else text, encoding="utf-8")
        written.append((entry.target, sha256_file(destination)))
    if ci and ci_template is None:
        if backend is None:
            proposals.append(f"--ci: {SPEC} names no push-script backend yet; set `integration: {PUSH_SCRIPT}: <backend>` first, then rerun the installer with --ci")
        elif backend == "none":
            proposals.append("--ci: the `none` backend has no review tool and no CI template; the maintainer's own CI, if any, runs the verification command")
        else:
            proposals.append(f"--ci: no CI template exists for the `{backend}` backend; a template joins the kit once a target on that host has tried it (Decision 0017 point 4)")
    for test_path, module_paths in test_pairs(entries).items():
        # kit v18, finding 1: the kit check runs no test module, so a kit test over a target-owned or changed module is named here
        affected = [path for path in module_paths if path in own or path in changed]
        if affected and test_path not in own:
            proposals.append(f"{test_path}: the kit's test copy tests {', '.join(affected)}, which the target owns or changed; "
                             f"run `python3 -m unittest {test_path}` in the target, since {VERIFICATION_COMMAND} runs no test module")
    for path in take_as_own:
        if path not in owned:
            # kit v14: --own acts only on a kit-written copy the target changed, during an upgrade
            proposals.append(f"--own {path}: not a kit-written copy changed by the target in this upgrade; ignored")
    worktrees = worktrees_ignore_proposal(target, spec)
    if worktrees is not None:
        proposals.append(worktrees)
    ruff = ruff_exclude_proposal(target, entries)
    if ruff is not None:
        proposals.append(ruff)
    claude_md = target / "CLAUDE.md"
    if claude_md.exists():
        if "@AGENTS.md" not in claude_md.read_text(encoding="utf-8", errors="replace"):
            proposals.append("CLAUDE.md: exists; add the line `@AGENTS.md` so the working guidance is read, or keep it separate on purpose")
    else:
        claude_md.write_text("@AGENTS.md\n", encoding="utf-8")
        written.append(("CLAUDE.md", sha256_file(claude_md)))
    # kit v51 (Decision 0049 point 2): the current hand-off is the gitignored working note HANDOFF.md.
    gitignore = target / ".gitignore"
    if not inside_target(gitignore, target):
        proposals.append(f".gitignore: is not a regular file, is or lies under a symbolic link, or resolves outside the target; "
                         f"add the line `{HANDOFF_IGNORE}` by hand so the working note is never committed")
    else:
        # PAES-098 round 1: decided by Git's effective answer, and appended as bytes, so no existing rule is changed
        appended = ensure_handoff_ignored(gitignore, target)
        if appended:
            written.append((".gitignore", sha256_file(gitignore)))
        if appended is None:
            proposals.append(f".gitignore: could not be read or appended (unreadable, or not a regular file); "
                             f"add the line `{HANDOFF_IGNORE}` by hand so the working note is never committed")
        elif handoff_ignored(target) is False:
            proposals.append(f".gitignore: Git still does not ignore {HANDOFF_IGNORE} after the installer appended it; "
                             f"check `git check-ignore -v --no-index {HANDOFF_IGNORE}` before any commit")
    target_notice = target / NOTICE
    if target_notice.exists() and not upgrade:
        skipped.append((NOTICE, "exists in the target; not overwritten"))
    else:
        # kit v12: on upgrade only the target's own copies stay `skipped`; a refused modified copy gets the export's digest
        target_notice.parent.mkdir(parents=True, exist_ok=True)
        marked = own if upgrade else {path for path, _ in skipped}
        text = installed_notice(notice, marked, changed)
        if upgrade:
            # kit v13: the upgrade leaves a record in the target beside its commit, the earlier lines carried forward
            refused = [path for path, reason in skipped if reason.startswith(("modified", "a symbolic link"))]
            old_commit = re.search(r"^origin_commit: (\S+)$", previous_notice, re.MULTILINE)
            new_version = _VERSION.search((source / MANIFEST).read_text(encoding="utf-8"))
            line = (f"- {_dt.date.today().isoformat()}: from origin commit {old_commit.group(1)[:12] if old_commit else 'unknown'}"
                    f" (kit version {previous_version.group(1) if previous_version else 'unknown'}) to {commit[:12]}"
                    f" (kit version {new_version.group(1)}); files written: {len(written)}; owned: {', '.join(owned) or 'none'};"
                    f" refused: {', '.join(refused) or 'none'}")
            text = with_upgrade_record(text, upgrade_lines(previous_notice) + [line])
        target_notice.write_text(text, encoding="utf-8")
        written.append((NOTICE, sha256_file(target_notice)))
    checklist = [
        f"review the merge proposals above, if any; a written {PROPOSED_SETTINGS} is the settings merge ready to adopt or discard",
        "decide whether any git hook the target already had stays beside the kit's hooks",
        *FIRST_RUN_STEPS,
        f"only after the three first-run steps, run `{VERIFICATION_COMMAND}` in the target and quote its result; {COMMIT_FIRST_NOTE}",
        f"choose the integration path in {SPEC}: `{PUSH_SCRIPT}: github`, `{PUSH_SCRIPT}: none` or `maintainer pushes`; scripts/push_increment.py runs only under the first two and never merges",
        f"then test the kit in a session opened in this checkout: look for the session banner, then paste: {FIRST_SESSION_PROMPT}",
        f"to upgrade later, run the kit.py of the newer export (`python3 <export>/scripts/kit.py install ...`): {UPGRADE_NOTE}",
        f"after each merged pull request, retire its branch as {NOTICE} says under `Retiring an increment branch`",
    ]
    unguarded = spec is None or mode == UNGUARDED_MODE
    if mode == UNGUARDED_MODE:
        checklist.append(f"unguarded mode, `isolation: {UNGUARDED_MODE}` in {SPEC}: {UNGUARDED_LINE}")
    elif unguarded:
        checklist.append(f"unguarded mode, no {SPEC} before this install, so {SETTINGS} carries no sandbox block: "
                         f"{UNGUARDED_LINE}; the written {SPEC} names `isolation: {NATIVE_MODE}`")
    report = {
        "result": "PASS",
        "project_name": project_name,
        "origin_commit": commit,
        "target": report_relative(target),
        "written": [{"path": path, "sha256": digest} for path, digest in written],
        "skipped": [{"path": path, "reason": reason} for path, reason in skipped],
        "proposals": proposals,
        "checklist": checklist,
        "upgrade": upgrade,
        "isolation": mode,
        "unguarded": unguarded,
    }
    if report_path is not None:
        if report_path.exists():  # unreachable after the check above; kept so that the report never overwrites anything
            raise FileExistsError(f"report exists and is not overwritten: {report_path}")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report_markdown(report), encoding="utf-8")
        report["report"] = report_relative(report_path, target)
    return report


def report_markdown(report: dict[str, object]) -> str:
    # kit v12: an upgrade overwrites the copies still at the installed digest, and the report says so
    done = ("Kit copies still at the installed notice's digest and the notice were overwritten; nothing was deleted."
            if report.get("upgrade") else "Nothing was overwritten or deleted.")
    lines = [
        f"# Kit install report for {report['project_name']}",
        "",
        f"Origin commit: `{report['origin_commit']}`. Target: `{report['target']}`. {done}",
        "",
    ]
    if report.get("unguarded"):  # kit v39 (Decision 0037 point 2), kit v43 (Decision 0038 point 1)
        named = f"`isolation: {UNGUARDED_MODE}`" if report.get("isolation") == UNGUARDED_MODE else f"no {SPEC} before this install"
        lines += [f"Unguarded mode ({named}): {UNGUARDED_LINE}.", ""]
    lines += [
        "## Written",
        "",
        "| Path | SHA-256 |",
        "| --- | --- |",
    ]
    lines += [f"| `{item['path']}` | `{item['sha256']}` |" for item in report["written"]] or ["| (none) | |"]
    lines += ["", "## Skipped", ""]
    lines += [f"- `{item['path']}`: {item['reason']}" for item in report["skipped"]] or ["- (none)"]
    lines += ["", "## Merge proposals, for the maintainer", ""]
    lines += [f"- {item}" for item in report["proposals"]] or ["- (none)"]
    lines += ["", "## Checklist", ""]
    lines += [f"{index}. {item}" for index, item in enumerate(report["checklist"], 1)]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export or install the PAES portable kit.")
    sub = parser.add_subparsers(dest="command", required=True)
    exp = sub.add_parser("export", help="copy the kit to a directory with a notice and digests")
    exp.add_argument("--root", type=Path, default=Path.cwd())
    exp.add_argument("--out", type=Path, required=True)
    dig = sub.add_parser("digests", help=f"rewrite {DIGESTS} from the manifest and the copies in the working tree (kit v17, Decision 0025); the only writer; origin only")
    dig.add_argument("--root", type=Path, default=Path.cwd())
    ins = sub.add_parser("install", help="write the kit into a target, only where files are missing; with --upgrade, "
                         "also replace kit copies still at the installed notice's digest")
    ins.add_argument("--from", dest="source", type=Path, default=Path.cwd(), help="an export directory or the PAES root")
    ins.add_argument("--target", type=Path, required=True)
    ins.add_argument("--project-name", help=f"the target's name; required for an install, read from the target's {SPEC} when "
                     "absent under --upgrade (kit v19)")
    ins.add_argument("--report", type=Path, help=f"report file; default <target>/{DEFAULT_REPORT} for an install and "
                     f"<target>/{UPGRADE_REPORT} for an upgrade, dated today with the export's kit version (kit v19); never overwritten")
    ins.add_argument("--no-report", action="store_true")
    ins.add_argument("--ci", action="store_true", help="also write the CI workflow template of the specification's review backend, when one exists")
    ins.add_argument("--upgrade", action="store_true", help="over an installed kit: overwrite a copy only when it still carries the "
                     "installed notice's digest, refuse a modified one by name, rewrite the notice (kit v12) with a dated upgrade line (kit v13)")
    ins.add_argument("--own", action="append", default=[], metavar="TARGET_PATH",
                     help="with --upgrade, repeatable: take a kit-written copy the target changed as the target's own, so the notice marks "
                     "it `modified` and the kit check stops digest-checking it until it is back at the export's bytes (kit v14); without "
                     "it a modified copy is refused by name and keeps failing the digest check")
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            # PAES-103 (ruling S2-1): the export is the boundary, so it fails without the project's terms and on any finding
            root, out = args.root.resolve(), args.out.resolve()
            terms = load_private_terms(root)
            if terms is None:
                print(json.dumps({"result": "FAIL", "reason": PRIVATE_TERMS_MISSING,
                                  "error": f"{PRIVATE_TERMS_FILE} is absent from the checkout root or holds no term; create "
                                           "it there, one term per line, before exporting"}, indent=2))
                return 1
            result = export(root, out)
            findings = private_content_findings(out, terms)
            if findings:
                print(json.dumps({"result": "FAIL", "reason": PRIVATE_CONTENT, "findings": findings,
                                  "error": "the export holds private content; do not share it"}, indent=2))
                return 1
        elif args.command == "digests":
            result = write_digests(args.root.resolve())
        else:
            target = args.target.resolve()
            source = args.source.resolve()
            if args.no_report:
                report_path = None
            elif args.report:
                report_path = args.report.resolve()
            else:
                report_path = target / (default_upgrade_report(source) if args.upgrade else DEFAULT_REPORT)
            result = install(source, target, args.project_name, report_path, ci=args.ci, upgrade=args.upgrade,
                             take_as_own=tuple(args.own))
    except (ValueError, FileNotFoundError, FileExistsError, OSError) as error:
        print(json.dumps({"result": "FAIL", "error": str(error)}, indent=2))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
