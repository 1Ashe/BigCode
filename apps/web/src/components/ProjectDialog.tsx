import { FolderPlus, LoaderCircle, X } from "lucide-react";
import { useEffect, useState } from "react";
import { createProject } from "../api";
import type { WorkspaceRegistry } from "../types";
import "./ProjectDialog.css";

interface ProjectDialogProps {
  open: boolean;
  onClose: () => void;
  onCreated: (registry: WorkspaceRegistry) => void;
}

export function ProjectDialog({ open, onClose, onCreated }: ProjectDialogProps) {
  const [name, setName] = useState("");
  const [path, setPath] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string>();

  useEffect(() => {
    if (open) {
      setName("");
      setPath("");
      setError(undefined);
    }
  }, [open]);

  if (!open) return null;

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!path.trim() || saving) return;
    setSaving(true);
    setError(undefined);
    try {
      onCreated(await createProject({ name: name.trim() || undefined, path: path.trim() }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="dialog-backdrop" role="presentation" onMouseDown={onClose}>
      <section
        className="project-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="project-dialog-title"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="dialog-header">
          <div>
            <FolderPlus size={21} />
            <h2 id="project-dialog-title">新建项目</h2>
          </div>
          <button type="button" className="dialog-close" aria-label="关闭" onClick={onClose}>
            <X size={18} />
          </button>
        </header>
        <form onSubmit={submit}>
          <label>
            项目名称（可选）
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="默认使用目录名"
            />
          </label>
          <label>
            默认工作路径
            <input
              required
              value={path}
              onChange={(event) => setPath(event.target.value)}
              placeholder="G:\\workspace\\project 或 /mnt/g/workspace/project"
            />
            <small>该项目中的 Agent 会话都会在这个目录下进行。</small>
          </label>
          {error && <p className="dialog-error">{error}</p>}
          <div className="dialog-actions">
            <button type="button" className="secondary-button" onClick={onClose}>
              取消
            </button>
            <button type="submit" className="primary-button" disabled={!path.trim() || saving}>
              {saving && <LoaderCircle size={15} className="spin" />}
              创建并进入项目
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
