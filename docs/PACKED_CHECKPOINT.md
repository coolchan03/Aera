# Guarded packed Git checkpoints

P: storage made normal Git staging of small files take more than 45 minutes without an updated index. This helper writes a normal Git pack through `git fast-import`, verifies its contents, then advances only the named worktree branch with a compare-and-swap update and synchronizes that worktree index. It does not push or modify working files except an explicitly requested mechanics receipt.

## Invocation

Run the helper from Python with an absolute P: recipe filename:

```powershell
python -I -B "P:\AI Projects\Aera-workspaces\upstream-audit\scripts\packed_checkpoint.py" --recipe "P:\AI Projects\Aera\.tmp\owned-checkpoint-recipe.json"
```

The JSON recipe requires `worktree`, `branch`, `expected_parent` (an exact 40-character commit), `message`, and an explicit list of relative file `paths`. The optional mappings `expected_sha256` and `protected_sha256` contain lowercase SHA-256 digests.

- `expected_sha256` freezes reviewed working-file inputs. It may also name explicitly excluded dependencies listed in `allowed_unstaged_paths`; those dependencies are checked and never imported.
- `protected_sha256` requires those selected files to retain their exact raw bytes inside Git. This is required for copied upstream sources, license notices and hash-protected generated artifacts.
- `checks` is a list of objects containing a relative JSON evidence `path` and an `expect` mapping. Dot-separated keys select nested object fields or numeric array positions.
- `record_path` optionally adds a tracked mechanics receipt. Omit it to preserve an exact requested file count. A separate P: temporary receipt is always saved after successful completion.
- `approved_ignored_paths` names individual already-approved deliverables that match existing ignore rules. The default refuses ignored files. This does not authorize archive directories or unrelated ignored content.

## Guards

The helper requires P: inputs, an unchanged named branch and parent, no active index lock or unresolved merge, and no staged or tracked changes outside the explicit scope except named unstaged dependencies. It refuses path escapes, symbolic links, internal paths, custom clean filters, working-tree encodings, custom hooks directories, active commit/reference/index hooks and commit signing. Such policies require the normal Git path; this helper does not disable or bypass them.

Git itself computes each clean blob ID without writing it. The helper permits only unchanged bytes or CRLF-to-LF conversion that exactly matches that native result. Protected bytes cannot be converted. A unique temporary ref receives the pack with per-command `fastimport.unpackLimit=0`; no global Git configuration is changed. Before publication, the complete tree, original parent, every selected packed blob, working files, excluded dependency hashes and Git policy are rechecked. Publication uses an old-value-guarded update of the owned branch, followed by native index synchronization and final scope checks.

Only a narrow Windows/Git runtime environment is passed to subprocesses. P: supplies TEMP/TMP; credential and unknown environment variables are excluded. An inherited HOME is preserved unchanged so Git continues using its normal configuration lookup. The helper never prints inherited environments, credential values, unrestricted Git configuration, raw subprocess errors or arbitrary tracebacks.

The final output and separate receipt report the verified commit, parent, selected/protected counts, index synchronization and any permitted excluded working-tree changes. If a post-publication check fails, inspect the preserved verified commit and worktree index before retrying; the helper never resets working files.

## Verification scope

The synthetic unit tests exercise credential exclusion, inherited Git redirection refusal, policy-path retention, path restrictions, native blob transform matching, protected-byte invariance and exact tree comparison. Real checkpoint execution additionally verifies the actual repository policy, packed objects, full tree, branch and index. Neither the helper nor these tests imply that application or upstream native builds passed.
