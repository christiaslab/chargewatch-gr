# PAES kit notice

origin: paes
origin_commit: 35ef64fe7a5e3c7414081a03cf0d07fd77dadf51
exported: 2026-12-04
licence: Apache-2.0 (the exported kit, Decision 0049 point 7; LICENSE and NOTICE at the export root, full text in the section below)
copyright: Copyright 2026 Panagiotis Christias

The exported kit is granted under the Apache License, Version 2.0; inside the origin repository the same files are AGPL-3.0-only, and the Apache-2.0 grant attaches to exactly the files the manifest lists at the origin commit, byte-identical copies and rendered templates alike. Kit exports shipped before kit 51 stay under MIT.

Files below marked with a digest are byte-identical copies of the origin; templates are filled at install time and are not digest-checked; a line marked `skipped` names a file the target already had, which the installer left alone and does not digest-check; a line marked `modified` names a copy the kit wrote and the target changed since, which the maintainer took as the target's own with `install --upgrade --own <path>` and which is not digest-checked until it is back at a kit digest.

## Digests

37d595ea0cd2109596511195451aa1547349e5682a8220e8924e1759b17994d0  adapters/kit-manifest.yaml
template  adapters/project-spec.yaml
template  .claude/settings.json
7eb258a18da5024f1d44dac16502caa658d2516fbe1e4d96a011dcf7e9418c09  .claude/skills/commit-guard/SKILL.md
template  .claude/skills/verify-kit/SKILL.md
template  .claude/skills/publish-increment/SKILL.md
template  AGENTS.md
d3a8ca4f775064e5f1a051facbcce378e610d9200fedb47b585468ff04ff2257  scripts/hooks/session_start.py
61e89654182bc97eaf2da2344d87959aa23ee773556c97d6e30435505d01d962  scripts/hooks/pre_tool_secrets_guard.py
870f5e57e3fc96df5b20d3c71bba779cf3a0250ef6db2442fe90151363cfc08b  scripts/test_hooks.py
31a907772711bbc69804c838905b41ae99d27a3f0bb85f0cb4623db9debf497f  scripts/commit_guard.py
2af9569858100552e4eacd7398f4760a00f80247824fe90b963cb3533c772c36  scripts/pilot_core.py
11b2162c093e678fed283f335a7a258643225c5628cbd16725206834fa87f407  scripts/commit_rules.py
8cc87a939b285a480680d942398eb2f1cc9fa3b5ff3fb71579a91a8ea5793da1  scripts/test_commit_rules.py
a955dcf377459e1671bf14678a431f540be2bdf9aa1c12223d7399c778aa5674  scripts/commit_hygiene.py
473afcdbbb28650687873c93330a4db6b4c1c5cca9a04a370a870847390d8bf6  scripts/test_commit_hygiene.py
93edf2f47f622aab425918834a6961a3ff3d0bc8589791589ff95e7dd79a69ca  scripts/task_contract.py
43705bdd5a9fa4c3341caa1c0aed3f8b55c4ec1ebb70a90696a298f812e79c00  scripts/test_task_contract.py
c58a0b4f9f77339742dad4ee662086a02c27004c4ef06dc3ac88b3aa7d38ab08  scripts/kit.py
54670cc30d0e3e81c651b2dd34d7a9bf16f8ad8f8008e92732d473ff70d44a70  scripts/verify_kit.py
4c8b0044a33f59949650ae26c83ba428c3b585286b9b63d62a3e6754bf39f5fe  scripts/push_increment.py
794c2b0f0347659b6e1371b556b5ba33d9110feb8df040b82bbd37fb26fc2110  scripts/test_push_increment.py
07dd4e00b8714f12b2981e2b7cc84a7645e5a7a54658d023a28a5990ee07138c  scripts/handoff_check.py
0e75a3b67b526fbf2ab2d7cf066cb8e435578cfa955ade23e7f3781d2bcd70a9  scripts/test_handoff_check.py
cecf268218704fb010299671eff19ce4f9a611a10669b0e31ae5ec84c47f0112  adapters/kit-templates/HANDOFF.md.template
optional  .github/workflows/verify.yml  (written only when the installer is asked)
a14e95714586d6bcd94860aa718b51155c3fd9042996eb64c6344e17b34fd0de  contracts/task-contract.yaml
bd98b0eae055e9f29ded362367ff3551d8c1cf7ac6dece4e6302f84658e2a14b  contracts/role-contracts.yaml
1f2a297f5a6bcd8319ae88d69018177b7cedd06cc3a531e7636e8209c25d3da9  policies/stage-cards.md
ee0de367401604763a75db92b44ee541b6bf85dbdab57143af24fe39076c0f51  policies/contribution.md
daa9f9fa56327187fa00ce944f5c5bd4c43283a0e0add63c43f65a41eeb2f5c8  policies/worktree-flow.md
d9eec0aaca103a324f3ad952161e6bd4d4a634f7cc3daec2e9054c639f8bff70  policies/conform-review.md
73d78a4261e76062f72394943a3724e1cb9fa661e1fc7f985475b51dbf363b57  policies/child-session.md
0b02fabf6382c2029824089d12eb88aaffec4105b0fc8d3596f412945a3a31b0  tasks/TEMPLATE.json
d1c772364b43ceabd3205ff6e826e20a9b8336732c9adabfb069114544d751fb  docs/KIT_BOOK.md

## Retiring an increment branch

The push script, scripts/push_increment.py, creates an increment branch in this repository and opens its pull request; it never merges and never deletes. After the maintainer merges, and only once the forge shows the merge (`git ls-remote --heads origin` no longer lists the branch), retire it from the primary checkout, in order, as policies/worktree-flow.md rule 6 says: `git fetch --prune origin`, `git merge --ff-only origin/main`, `git worktree remove <worktree>` when a worktree holds the branch, then `git branch -D <branch>`.

## Upgrades

- 2026-10-08: from origin commit 6d72ca87020e (kit version 12) to cebe25e6c4a5 (kit version 17); files written: 9; owned: none; refused: none
- 2026-10-08: from origin commit cebe25e6c4a5 (kit version 17) to 7e6629a8222a (kit version 18); files written: 4; owned: none; refused: none
- 2026-10-10: from origin commit 7e6629a8222a (kit version 18) to e5bc4d7a8888 (kit version 19); files written: 2; owned: none; refused: none
- 2026-10-10: from origin commit e5bc4d7a8888 (kit version 19) to ecf63cd21d5f (kit version 22); files written: 5; owned: none; refused: none
- 2026-10-11: from origin commit ecf63cd21d5f (kit version 22) to 84e3dd371825 (kit version 25); files written: 3; owned: none; refused: none
- 2026-12-04: from origin commit 84e3dd371825 (kit version 25) to 35ef64fe7a5e (kit version 54); files written: 22; owned: none; refused: none

## Licence

PAES kit
Copyright 2026 Panagiotis Christias

This product includes the PAES portable kit, exported from its origin repository
and licensed under the Apache License, Version 2.0 (see LICENSE).

                                 Apache License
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
   limitations under the License.
