import {
  Bot,
  Clock3,
  Folder,
  FolderPlus,
  MessageSquare,
  PanelLeftClose,
  Plus,
  Settings2,
} from "lucide-react";
import type { SessionSummary, WebStatus, WorkspaceProject } from "../types";

interface SidebarProps {
  open: boolean;
  sessions: SessionSummary[];
  activeId?: string;
  status?: WebStatus;
  projects: WorkspaceProject[];
  currentProjectId?: string;
  onClose: () => void;
  onNew: () => void;
  onSelect: (id: string) => void;
  onSelectProject: (id: string) => void;
  onNewProject: () => void;
  onOpenSettings: () => void;
}

function workspaceName(path?: string) {
  if (!path) return "当前工作区";
  return (
    path
      .replace(/[\\/]$/, "")
      .split(/[\\/]/)
      .pop() ?? path
  );
}

function sessionDate(timestamp: number) {
  const date = new Date(timestamp);
  const today = new Date();
  if (date.toDateString() === today.toDateString())
    return date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  return date.toLocaleDateString("zh-CN", { month: "short", day: "numeric" });
}

export function Sidebar({
  open,
  sessions,
  activeId,
  status,
  projects,
  currentProjectId,
  onClose,
  onNew,
  onSelect,
  onSelectProject,
  onNewProject,
  onOpenSettings,
}: SidebarProps) {
  return (
    <>
      <button
        type="button"
        className={`sidebar-backdrop ${open ? "visible" : ""}`}
        aria-label="关闭会话列表"
        onClick={onClose}
      />
      <aside className={`sidebar ${open ? "open" : ""}`}>
        <div className="brand-row">
          <div className="brand-mark">
            <Bot size={22} strokeWidth={2.2} />
          </div>
          <div className="brand-copy">
            <strong>BigCode</strong>
            <span>AI coding agent</span>
          </div>
          <button
            type="button"
            className="icon-button sidebar-close"
            aria-label="收起会话列表"
            onClick={onClose}
          >
            <PanelLeftClose size={19} />
          </button>
        </div>

        <button type="button" className="new-chat-button" onClick={onNew}>
          <Plus size={18} />
          新建会话
        </button>

        <div className="session-section-title project-title">
          <Folder size={14} />
          项目
          <button type="button" className="project-add-button" aria-label="新建项目" onClick={onNewProject}>
            <FolderPlus size={15} />
            新建项目
          </button>
        </div>
        <div className="project-list">
          {projects.map((project) => (
            <button
              type="button"
              key={project.id}
              className={`project-item ${currentProjectId === project.id ? "active" : ""}`}
              title={project.path}
              onClick={() => onSelectProject(project.id)}
            >
              <Folder size={15} />
              <span>
                <strong>{project.name}</strong>
                <small>{project.path}</small>
              </span>
            </button>
          ))}
        </div>

        <div className="session-section-title">
          <Clock3 size={14} />
          最近对话
        </div>
        <nav className="session-list" aria-label="历史会话">
          {sessions.length === 0 ? (
            <div className="empty-sessions">
              <MessageSquare size={22} />
              <span>还没有历史对话</span>
              <small>从一个问题开始吧</small>
            </div>
          ) : (
            sessions.map((session) => (
              <button
                type="button"
                key={session.id}
                className={`session-item ${activeId === session.id ? "active" : ""}`}
                title={`会话 ID：${session.id}\n在 CLI 中使用 resume ${session.id} 继续`}
                onClick={() => onSelect(session.id)}
              >
                <MessageSquare size={16} />
                <span className="session-copy">
                  <strong>{session.title || "新对话"}</strong>
                  <small>{session.messageCount} 条消息</small>
                </span>
                <time>{sessionDate(session.updatedAt)}</time>
              </button>
            ))
          )}
        </nav>

        <div className="sidebar-footer">
          <div className="environment-row">
            <span className="status-dot" />
            <div>
              <strong>{status ? status.model || "未配置默认模型" : "正在读取模型…"}</strong>
              <span>{status?.project.name ?? workspaceName(status?.workspace)}</span>
            </div>
            {status?.version && <small>v{status.version}</small>}
          </div>
          <button type="button" className="sidebar-settings-button" onClick={onOpenSettings}>
            <Settings2 size={16} />
            模型与设置
          </button>
        </div>
      </aside>
    </>
  );
}
