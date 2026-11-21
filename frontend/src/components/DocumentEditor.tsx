import React, { useState, useEffect, useRef } from 'react';
import axios from 'axios';
import {
  ArrowLeft,
  Save,
  Trash2,
  Eye,
  Edit3,
  Columns,
  Heading1,
  Heading2,
  Heading3,
  Bold,
  Italic,
  Code,
  List,
  ListOrdered,
  CheckSquare,
  Quote,
  Link as LinkIcon,
  Table,
  Minus,
  Loader2,
  AlertCircle,
  CheckCircle2,
  FileText,
  Clock,
  User,
} from 'lucide-react';
import type { Document } from '../types/document';
import * as docApi from '../api/documents';
import { MarkdownRenderer } from './MarkdownRenderer';

interface DocumentEditorProps {
  projectId: string;
  document: Document | null; // null means creating a new document
  onBack: () => void;
  onSaved: (doc: Document) => void;
  onDeleted?: (docId: string) => void;
  canEdit?: boolean;
}

export const DocumentEditor: React.FC<DocumentEditorProps> = ({
  projectId,
  document,
  onBack,
  onSaved,
  onDeleted,
  canEdit = true,
}) => {
  const [title, setTitle] = useState(document?.title || '');
  const [content, setContent] = useState(document?.content || '');
  const [viewMode, setViewMode] = useState<'split' | 'edit' | 'preview'>(
    canEdit ? 'split' : 'preview'
  );
  const [isSaving, setIsSaving] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [showDeleteModal, setShowDeleteModal] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);

  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // Sync state when document prop changes
  useEffect(() => {
    Promise.resolve().then(() => {
      if (document) {
        setTitle(document.title);
        setContent(document.content);
        setHasUnsavedChanges(false);
      } else {
        setTitle('');
        setContent('');
        setHasUnsavedChanges(false);
      }
    });
  }, [document]);

  const activeViewMode = canEdit ? viewMode : 'preview';

  // Insert markdown snippet at cursor position
  const insertTextAtCursor = (prefix: string, suffix: string = '', defaultText: string = '') => {
    const textarea = textareaRef.current;
    if (!textarea) return;

    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    const selectedText = content.substring(start, end) || defaultText;
    const replacement = `${prefix}${selectedText}${suffix}`;

    const newContent = content.substring(0, start) + replacement + content.substring(end);
    setContent(newContent);
    setHasUnsavedChanges(true);

    setTimeout(() => {
      textarea.focus();
      textarea.setSelectionRange(
        start + prefix.length,
        start + prefix.length + selectedText.length
      );
    }, 0);
  };

  const handleSave = async () => {
    const cleanTitle = title.trim();
    if (!cleanTitle) {
      setError('Document title cannot be empty.');
      return;
    }

    setIsSaving(true);
    setError(null);
    setSuccess(null);

    try {
      if (document) {
        // Update existing document
        const updated = await docApi.updateDocument(document.id, {
          title: cleanTitle,
          content,
        });
        setHasUnsavedChanges(false);
        setSuccess('Document saved successfully.');
        setTimeout(() => setSuccess(null), 3000);
        onSaved(updated);
      } else {
        // Create new document
        const created = await docApi.createDocument(projectId, {
          title: cleanTitle,
          content,
        });
        setHasUnsavedChanges(false);
        setSuccess('Document created successfully.');
        setTimeout(() => setSuccess(null), 3000);
        onSaved(created);
      }
    } catch (err: unknown) {
      let msg = 'Failed to save document.';
      if (axios.isAxiosError(err) && err.response?.data) {
        const d = err.response.data as Record<string, unknown>;
        if (typeof d.detail === 'string') msg = d.detail;
        else if (Array.isArray(d.title) && typeof d.title[0] === 'string') msg = d.title[0];
      }
      setError(msg);
    } finally {
      setIsSaving(false);
    }
  };

  // Keyboard shortcut Ctrl+S / Cmd+S
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 's') {
        e.preventDefault();
        if (canEdit && !isSaving) {
          handleSave();
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  });

  const handleDelete = async () => {
    if (!document) return;
    setIsDeleting(true);
    setError(null);

    try {
      await docApi.deleteDocument(document.id);
      setShowDeleteModal(false);
      onDeleted?.(document.id);
      onBack();
    } catch (err: unknown) {
      let msg = 'Failed to delete document.';
      if (axios.isAxiosError(err) && err.response?.data) {
        const d = err.response.data as Record<string, unknown>;
        if (typeof d.detail === 'string') msg = d.detail;
      }
      setError(msg);
      setIsDeleting(false);
      setShowDeleteModal(false);
    }
  };

  return (
    <div className="flex flex-col h-full space-y-4">
      {/* Top Header Bar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-slate-800/80">
        <div className="flex items-center gap-3">
          <button
            type="button"
            id="doc-back-button"
            onClick={onBack}
            className="p-2 rounded-xl bg-slate-800/80 hover:bg-slate-800 text-slate-400 hover:text-white border border-slate-700/80 transition-colors cursor-pointer"
            title="Back to Documents"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>

          <div className="flex items-center gap-2">
            <div className="w-7 h-7 rounded-lg bg-indigo-600/20 text-indigo-400 flex items-center justify-center">
              <FileText className="w-4 h-4" />
            </div>
            <div className="flex flex-col">
              <span className="text-xs font-semibold text-white">
                {!canEdit
                  ? 'Document Preview'
                  : document
                    ? 'Edit Document'
                    : 'New Document'}
              </span>
              {document && (
                <div className="flex items-center gap-2 text-[10px] text-slate-500">
                  <span className="flex items-center gap-1">
                    <Clock className="w-3 h-3" />
                    Updated {new Date(document.updated_at).toLocaleDateString()}
                  </span>
                  {document.created_by_detail && (
                    <span className="flex items-center gap-1">
                      <User className="w-3 h-3" />
                      {document.created_by_detail.name || document.created_by_detail.email}
                    </span>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>

        {/* View Mode & Action Buttons */}
        <div className="flex items-center gap-2 self-end sm:self-auto">
          {/* View mode switcher */}
          <div className="flex items-center p-0.5 rounded-xl bg-[#0c101c] border border-slate-800">
            {canEdit && <button
              type="button"
              id="view-mode-edit-btn"
              onClick={() => setViewMode('edit')}
              className={`p-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${
                activeViewMode === 'edit'
                  ? 'bg-indigo-600/20 text-indigo-300 border border-indigo-500/30'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
              title="Editor Only"
            >
              <Edit3 className="w-3.5 h-3.5" />
            </button>}
            {canEdit && <button
              type="button"
              id="view-mode-split-btn"
              onClick={() => setViewMode('split')}
              className={`p-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer hidden md:flex ${
                activeViewMode === 'split'
                  ? 'bg-indigo-600/20 text-indigo-300 border border-indigo-500/30'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
              title="Split View"
            >
              <Columns className="w-3.5 h-3.5" />
            </button>}
            <button
              type="button"
              id="view-mode-preview-btn"
              onClick={() => setViewMode('preview')}
              className={`p-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${
                activeViewMode === 'preview'
                  ? 'bg-indigo-600/20 text-indigo-300 border border-indigo-500/30'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
              title="Preview Only"
            >
              <Eye className="w-3.5 h-3.5" />
            </button>
          </div>

          {/* Delete button (if existing doc & canEdit) */}
          {document && canEdit && (
            <button
              type="button"
              id="delete-doc-button"
              onClick={() => setShowDeleteModal(true)}
              className="p-2 rounded-xl bg-slate-800/60 hover:bg-rose-500/10 text-slate-400 hover:text-rose-400 border border-slate-700/60 hover:border-rose-500/30 transition-colors cursor-pointer"
              title="Delete Document"
            >
              <Trash2 className="w-4 h-4" />
            </button>
          )}

          {/* Save button */}
          {canEdit && (
            <button
              type="button"
              id="save-doc-button"
              onClick={handleSave}
              disabled={isSaving || !title.trim()}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-all shadow-sm shadow-indigo-600/30 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {isSaving ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  <span>Saving...</span>
                </>
              ) : (
                <>
                  <Save className="w-3.5 h-3.5" />
                  <span>Save</span>
                </>
              )}
            </button>
          )}
        </div>
      </div>

      {/* Alerts */}
      {error && (
        <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 flex items-center justify-between text-xs text-rose-400">
          <div className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => setError(null)} className="p-1 hover:text-white">
            &times;
          </button>
        </div>
      )}

      {success && (
        <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-between text-xs text-emerald-400">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 shrink-0" />
            <span>{success}</span>
          </div>
          <button type="button" onClick={() => setSuccess(null)} className="p-1 hover:text-white">
            &times;
          </button>
        </div>
      )}

      {/* Title Input */}
      <div className="flex items-center gap-3">
        <input
          id="doc-title-input"
          type="text"
          placeholder="Document Title (e.g. Architecture RFC, API Specifications)..."
          value={title}
          disabled={!canEdit}
          onChange={(e) => {
            setTitle(e.target.value);
            setHasUnsavedChanges(true);
            if (error) setError(null);
          }}
          className="flex-1 px-4 py-2.5 rounded-xl bg-[#0c101c] border border-slate-800 focus:border-indigo-500 text-sm font-semibold text-white placeholder-slate-500 outline-none transition-colors disabled:opacity-75"
        />
        {hasUnsavedChanges && (
          <span className="text-[11px] font-mono text-amber-400/90 bg-amber-500/10 border border-amber-500/20 px-2 py-1 rounded-lg shrink-0">
            Unsaved changes
          </span>
        )}
      </div>

      {/* Markdown Toolbar (visible in edit or split mode when editable) */}
      {canEdit && (activeViewMode === 'edit' || activeViewMode === 'split') && (
        <div className="flex items-center flex-wrap gap-1 p-1.5 rounded-xl bg-[#0c101c] border border-slate-800 text-slate-400 text-xs select-none">
          <button
            type="button"
            onClick={() => insertTextAtCursor('# ', '', 'Heading 1')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Heading 1"
          >
            <Heading1 className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => insertTextAtCursor('## ', '', 'Heading 2')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Heading 2"
          >
            <Heading2 className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => insertTextAtCursor('### ', '', 'Heading 3')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Heading 3"
          >
            <Heading3 className="w-3.5 h-3.5" />
          </button>

          <span className="w-px h-4 bg-slate-800 mx-1" />

          <button
            type="button"
            onClick={() => insertTextAtCursor('**', '**', 'bold text')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Bold"
          >
            <Bold className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => insertTextAtCursor('*', '*', 'italic text')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Italic"
          >
            <Italic className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => insertTextAtCursor('`', '`', 'code')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Inline Code"
          >
            <Code className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => insertTextAtCursor('```\n', '\n```', 'console.log("Hello, ProjectOS!");')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer text-[10px] font-mono"
            title="Code Block"
          >
            {'{ }'}
          </button>

          <span className="w-px h-4 bg-slate-800 mx-1" />

          <button
            type="button"
            onClick={() => insertTextAtCursor('> ', '', 'Quote message')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Quote"
          >
            <Quote className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => insertTextAtCursor('- ', '', 'List item')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Bullet List"
          >
            <List className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => insertTextAtCursor('1. ', '', 'Numbered item')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Numbered List"
          >
            <ListOrdered className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => insertTextAtCursor('- [ ] ', '', 'Task item')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Task List"
          >
            <CheckSquare className="w-3.5 h-3.5" />
          </button>

          <span className="w-px h-4 bg-slate-800 mx-1" />

          <button
            type="button"
            onClick={() => insertTextAtCursor('[', '](https://example.com)', 'Link title')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Link"
          >
            <LinkIcon className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() =>
              insertTextAtCursor(
                '| Feature | Status | Notes |\n| :--- | :--- | :--- |\n| Phase 1 | Complete | Core engine |\n| Phase 2 | In Progress | Documentation hub |\n'
              )
            }
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Table"
          >
            <Table className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => insertTextAtCursor('\n---\n')}
            className="p-1.5 rounded-lg hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
            title="Divider"
          >
            <Minus className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Editor & Preview Area */}
      <div className="flex-1 grid grid-cols-1 md:grid-cols-2 gap-4 min-h-[500px]">
        {/* Editor Pane */}
        {(activeViewMode === 'edit' || activeViewMode === 'split') && (
          <div
            className={`flex flex-col bg-[#0c101c] border border-slate-800/80 rounded-2xl overflow-hidden shadow-inner ${
              activeViewMode === 'edit' ? 'col-span-full' : ''
            }`}
          >
            <div className="px-4 py-2 border-b border-slate-800/60 bg-[#090d16]/50 flex items-center justify-between text-[11px] text-slate-400 font-mono">
              <span>MARKDOWN SOURCE</span>
              <span>{content.length} chars</span>
            </div>
            <textarea
              ref={textareaRef}
              id="doc-content-textarea"
              placeholder="Write your document content using standard Markdown syntax..."
              value={content}
              disabled={!canEdit}
              onChange={(e) => {
                setContent(e.target.value);
                setHasUnsavedChanges(true);
              }}
              className="flex-1 w-full p-4 bg-transparent text-slate-100 font-mono text-xs leading-relaxed outline-none resize-none placeholder-slate-600 disabled:opacity-75 min-h-[450px]"
            />
          </div>
        )}

        {/* Preview Pane */}
        {(activeViewMode === 'preview' || activeViewMode === 'split') && (
          <div
            className={`flex flex-col bg-[#0c101c] border border-slate-800/80 rounded-2xl overflow-hidden shadow-inner ${
              activeViewMode === 'preview' ? 'col-span-full' : ''
            }`}
          >
            <div className="px-4 py-2 border-b border-slate-800/60 bg-[#090d16]/50 flex items-center justify-between text-[11px] text-slate-400 font-mono">
              <span>PREVIEW</span>
              <span className="text-emerald-400/80">RENDERED GFM</span>
            </div>
            <div className="flex-1 p-6 overflow-y-auto min-h-[450px]">
              <MarkdownRenderer content={content} />
            </div>
          </div>
        )}
      </div>

      {/* Delete Confirmation Modal */}
      {showDeleteModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-in fade-in duration-150">
          <div className="w-full max-w-sm bg-[#111625] border border-slate-800 rounded-2xl p-6 space-y-4 shadow-2xl">
            <div className="flex items-center gap-3 text-rose-400">
              <div className="w-8 h-8 rounded-lg bg-rose-500/10 border border-rose-500/20 flex items-center justify-center">
                <Trash2 className="w-4 h-4" />
              </div>
              <h3 className="text-sm font-semibold text-white">Delete Document</h3>
            </div>
            <p className="text-xs text-slate-300 leading-relaxed">
              Are you sure you want to permanently delete{' '}
              <span className="font-semibold text-white">&quot;{title}&quot;</span>? This action
              cannot be undone.
            </p>
            <div className="flex items-center justify-end gap-3 pt-2">
              <button
                type="button"
                onClick={() => setShowDeleteModal(false)}
                disabled={isDeleting}
                className="px-3.5 py-1.5 text-xs font-medium text-slate-300 hover:text-white bg-slate-800/80 hover:bg-slate-800 rounded-xl transition-colors cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                id="confirm-delete-doc-btn"
                onClick={handleDelete}
                disabled={isDeleting}
                className="px-3.5 py-1.5 text-xs font-medium text-white bg-rose-600 hover:bg-rose-500 rounded-xl transition-colors cursor-pointer disabled:opacity-50"
              >
                {isDeleting ? 'Deleting...' : 'Delete Permanently'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
