import re
from shutil import rmtree
import subprocess
from uuid import uuid4

import edit_config
from editor_validation import Finding, surface_finding, validate_dat, validate_source
from lta_edit import LtaDocument
import edit_save
from edit_protocol import decimal_line, object_token
from edit_save import _SourceBytes, _replace_source
from guard import project_path


def _retain_validation_output(stem, failed):
    root = project_path(edit_config.ROOT, edit_config.ROOT / "build/logs")
    output = project_path(edit_config.ROOT, root / stem)
    if not output.is_dir():
        return
    if not failed:
        rmtree(output)
        return
    # Mark only finished failures so an independent check cannot prune an active compile.
    (output / ".validation-failed").touch()
    runs = []
    for path in root.iterdir():
        if re.fullmatch(r"Validate_[0-9a-f]{32}", path.name):
            try:
                marker = project_path(edit_config.ROOT, path / ".validation-failed")
                runs.append((marker.stat().st_mtime_ns, path))
            except FileNotFoundError:
                continue
    for _, path in sorted(runs, reverse=True)[5:]:
        try:
            rmtree(project_path(edit_config.ROOT, path))
        except FileNotFoundError:
            pass


class ValidationEdits:
    def _validate_snapshot(self, data, verified, base, packed, *, headless=False):
        temporary = None
        failed = True
        try:
            findings = self._source_findings(_SourceBytes(data), verified, base, LtaDocument(data))
            if any(item.severity != "info" or item.incomplete for item in findings):
                return findings
            if packed is None:
                if base is None:
                    if headless and self.target is not None:
                        return [Finding("warning", "Validation", "Compiled checks require a converted base",
                                        incomplete=True)]
                    return findings
                folder = "build/editor-state/validation" if headless else "dedit_project/Worlds/user"
                candidate = project_path(edit_config.ROOT, edit_config.ROOT / folder /
                                         f"Validate_{uuid4().hex}.lta")
                if headless:
                    candidate.parent.mkdir(parents=True, exist_ok=True)
                _replace_source(candidate, data, first_copy=True)
                temporary = candidate
                options = {"validation_source": temporary} if headless else {}
                result = edit_save.compile_with_lithedit(temporary.stem, base_name=base.stem, **options)
                if not result.ok or result.dat is None:
                    message = result.message or "No preview DAT produced"
                    return [Finding("error", "Preview compile", message, incomplete=True)]
                packed = result.dat
            findings.extend(validate_dat(packed, data, edit_config.ROOT))
            failed = any(item.severity == "error" or item.incomplete for item in findings)
            return findings
        except (OSError, ValueError, RuntimeError, ImportError, subprocess.SubprocessError) as error:
            return [Finding("warning", "Validation", f"Required checks could not run: {error}",
                            incomplete=True)]
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
                _retain_validation_output(temporary.stem, failed)

    def _validation_lines(self):
        root = self.doc._texture_root
        if root is None or root == edit_config.ROOT / "build/editor-textures":
            root = edit_config.ROOT / "dedit_project"
        replies = ["validation-list"]
        for finding in [surface_finding(self.surface_report(reload_tags=True)),
                        *validate_source(self.doc, root, resolved=self._validation_assets), *self._heavy_findings]:
            replies.append(" ".join(("validation-row", finding.severity,
                                     object_token(finding.check), object_token(finding.message))))
            for node, name, position in finding.refs:
                row = f"validation-ref {node} {object_token(name or f'Node #{node}')}"
                replies.append(decimal_line(row, position) if not node and position else row)
        return [*replies, "validation-list-end"]

    def _focus_finding(self, node):
        if self.doc.has_brush(node):
            return [*self._select(node), *self._focus()]
        try:
            actor = self.doc.object(node)
        except KeyError:
            return []
        if actor.position is None:
            return []
        return [*self._select(None), f"validation-select-object {node}",
                decimal_line("focus", (*actor.position, 32))]
