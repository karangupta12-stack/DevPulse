import React, { useState, useEffect, useCallback } from 'react';
import axios from 'axios';
import {
  FileText,
  Plus,
  Search,
  Loader2,
  AlertCircle,
  Calendar,
  User,
  ArrowRight,
  BookOpen,
  Trash2,
} from 'lucide-react';
import type { Project } from '../types/workspace';
import type { Document } from '../types/document';
import * as docApi from '../api/documents';
import { DocumentEditor } from './DocumentEditor';

interface ProjectDocsProps {
  project: Project;
  canEdit?: boolean;
}

export const ProjectDocs: React.FC<ProjectDocsProps> = ({
  project,
  canEdit = true,
}) => {
  const [documents, setDocuments] = useState<Document[]>([]);
  const [selectedDoc, setSelectedDoc] = useState<Document | null>(null);
  const [isCreating, setIsCreating] = useState<boolean>(false);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [docToDelete, setDocToDelete] = useState<Document | null>(null);
  const [isDeleting, setIsDeleting] = useState<boolean>(false);

  const fetchDocs = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const data = await docApi.getProjectDocuments(project.id);
      setDocuments(data);
    } catch (err: unknown) {
      let msg = 'Failed to load documents.';
      if (axios.isAxiosError(err) && err.response?.data) {
        const d = err.response.data as Record<string, unknown>;
        if (typeof d.detail === 'string') msg = d.detail;
      }
      setError(msg);
    } finally {
      setIsLoading(false);
    }
  }, [project.id]);

  useEffect(() => {
    Promise.resolve().then(() => {
      fetchDocs();
    });
  }, [fetchDocs]);

  const handleDocumentSaved = (savedDoc: Document) => {
    setDocuments((prev) => {
      const exists = prev.some((d) => d.id === savedDoc.id);
      if (exists) {
        return prev.map((d) => (d.id === savedDoc.id ? savedDoc : d));
      }
      return [savedDoc, ...prev];
    });
    setSelectedDoc(savedDoc);
    setIsCreating(false);
  };

  const handleDocumentDeleted = (deletedId: string) => {
    setDocuments((prev) => prev.filter((d) => d.id !== deletedId));
    if (selectedDoc?.id === deletedId) {
      setSelectedDoc(null);
    }
  };

  const handleConfirmDelete = async () => {
    if (!docToDelete) return;
    setIsDeleting(true);
    try {
      await docApi.deleteDocument(docToDelete.id);
      handleDocumentDeleted(docToDelete.id);
      setDocToDelete(null);
    } catch {
      setError('Failed to delete document.');
    } finally {
      setIsDeleting(false);
    }
  };

  // If editing or creating a document
  if (isCreating || selectedDoc) {
    return (
      <DocumentEditor
        projectId={project.id}
        document={selectedDoc}
        canEdit={canEdit}
        onBack={() => {
          setSelectedDoc(null);
          setIsCreating(false);
        }}
        onSaved={handleDocumentSaved}
        onDeleted={handleDocumentDeleted}
      />
    );
  }

  const filteredDocs = documents.filter((doc) => {
    const q = searchQuery.toLowerCase().trim();
    if (!q) return true;
    return (
      doc.title.toLowerCase().includes(q) ||
      doc.content.toLowerCase().includes(q)
    );
  });

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-slate-800/80">
        <div>
          <div className="flex items-center gap-2">
            <div className="w-7 h-7 rounded-lg bg-indigo-600/20 text-indigo-400 flex items-center justify-center">
              <BookOpen className="w-4 h-4" />
            </div>
            <h3 className="text-base font-bold text-white tracking-tight">
              Documentation Hub
            </h3>
            <span className="px-2 py-0.5 rounded-full text-[11px] font-mono bg-slate-800 text-slate-300 border border-slate-700">
              {documents.length}
            </span>
          </div>
          <p className="text-xs text-slate-400 mt-1">
            Wikis, technical RFCs, and markdown documentation for {project.name}.
          </p>
        </div>

        {canEdit && (
          <button
            type="button"
            id="create-new-doc-btn"
            onClick={() => {
              setSelectedDoc(null);
              setIsCreating(true);
            }}
            className="inline-flex items-center gap-2 px-3.5 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-all shadow-sm shadow-indigo-600/30 cursor-pointer self-start sm:self-auto"
          >
            <Plus className="w-4 h-4" />
            <span>New Document</span>
          </button>
        )}
      </div>

      {/* Error alert */}
      {error && (
        <div className="p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/20 flex items-center justify-between text-xs text-rose-400">
          <div className="flex items-center gap-2.5">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={fetchDocs}
            className="underline hover:text-white"
          >
            Retry
          </button>
        </div>
      )}

      {/* Search Bar */}
      {documents.length > 0 && (
        <div className="flex items-center justify-between gap-4">
          <div className="relative flex-1 max-w-sm">
            <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="text"
              id="search-docs-input"
              placeholder="Search documentation by title or content..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full pl-9 pr-3 py-2 text-xs rounded-xl bg-[#0c101c] border border-slate-800 text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 transition-colors"
            />
          </div>
          <span className="text-xs text-slate-400">
            Showing <span className="text-white font-medium">{filteredDocs.length}</span> document{filteredDocs.length === 1 ? '' : 's'}
          </span>
        </div>
      )}

      {/* Content states */}
      {isLoading ? (
        <div className="py-20 flex flex-col items-center justify-center text-slate-400 gap-3">
          <Loader2 className="w-7 h-7 animate-spin text-indigo-400" />
          <span className="text-xs">Loading project documents...</span>
        </div>
      ) : filteredDocs.length === 0 ? (
        <div className="py-16 px-6 rounded-2xl bg-[#0c101c] border border-slate-800/80 text-center flex flex-col items-center justify-center max-w-md mx-auto">
          <div className="w-12 h-12 rounded-2xl bg-indigo-600/15 border border-indigo-500/30 flex items-center justify-center text-indigo-400 mb-4">
            <FileText className="w-6 h-6" />
          </div>
          <h4 className="text-sm font-semibold text-white">
            {searchQuery ? 'No documents match your query' : 'No documentation yet'}
          </h4>
          <p className="text-xs text-slate-400 mt-1.5 max-w-xs leading-relaxed mb-5">
            {searchQuery
              ? 'Try searching with different keywords or clear the search filter.'
              : 'Create architecture guides, engineering runbooks, or team meeting notes in Markdown.'}
          </p>
          {canEdit && !searchQuery && (
            <button
              type="button"
              id="empty-create-doc-btn"
              onClick={() => {
                setSelectedDoc(null);
                setIsCreating(true);
              }}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-colors cursor-pointer"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>Create First Document</span>
            </button>
          )}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {filteredDocs.map((doc) => {
            const previewSnippet = doc.content
              ? doc.content.replace(/[#*`_[\]()]/g, '').slice(0, 140)
              : 'No content in this document yet.';

            return (
              <div
                key={doc.id}
                id={`doc-card-${doc.id}`}
                onClick={() => setSelectedDoc(doc)}
                className="group p-5 rounded-2xl bg-[#0c101c] border border-slate-800/80 hover:border-indigo-500/40 hover:bg-slate-900/40 transition-all flex flex-col justify-between cursor-pointer shadow-lg"
              >
                <div>
                  <div className="flex items-start justify-between gap-3 mb-2.5">
                    <div className="flex items-center gap-2 min-w-0">
                      <div className="w-7 h-7 rounded-lg bg-indigo-500/10 text-indigo-400 border border-indigo-500/20 flex items-center justify-center shrink-0">
                        <FileText className="w-3.5 h-3.5" />
                      </div>
                      <h4 className="text-xs font-semibold text-white group-hover:text-indigo-300 transition-colors truncate">
                        {doc.title}
                      </h4>
                    </div>

                    {canEdit && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setDocToDelete(doc);
                        }}
                        className="p-1.5 text-slate-500 hover:text-rose-400 hover:bg-rose-500/10 rounded-lg transition-colors cursor-pointer"
                        title="Delete document"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>

                  <p className="text-[11px] text-slate-400 leading-relaxed line-clamp-3 mb-4">
                    {previewSnippet}
                  </p>
                </div>

                <div className="pt-3 border-t border-slate-800/60 flex items-center justify-between text-[10px] text-slate-500">
                  <div className="flex items-center gap-2 truncate">
                    {doc.created_by_detail ? (
                      <span className="flex items-center gap-1 truncate text-slate-400">
                        <User className="w-3 h-3 text-indigo-400" />
                        <span className="truncate">
                          {doc.created_by_detail.name || doc.created_by_detail.email}
                        </span>
                      </span>
                    ) : (
                      <span className="flex items-center gap-1">
                        <Calendar className="w-3 h-3" />
                        {new Date(doc.updated_at).toLocaleDateString()}
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-1 text-indigo-400 font-medium group-hover:translate-x-0.5 transition-transform shrink-0">
                    <span>Open</span>
                    <ArrowRight className="w-3 h-3" />
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Delete Confirmation Modal */}
      {docToDelete && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-in fade-in duration-150">
          <div className="w-full max-w-sm bg-[#111625] border border-slate-800 rounded-2xl p-6 space-y-4 shadow-2xl">
            <div className="flex items-center gap-3 text-rose-400">
              <div className="w-8 h-8 rounded-lg bg-rose-500/10 border border-rose-500/20 flex items-center justify-center">
                <Trash2 className="w-4 h-4" />
              </div>
              <h3 className="text-sm font-semibold text-white">Delete Document</h3>
            </div>
            <p className="text-xs text-slate-300 leading-relaxed">
              Are you sure you want to delete{' '}
              <span className="font-semibold text-white">&quot;{docToDelete.title}&quot;</span>?
              This action cannot be undone.
            </p>
            <div className="flex items-center justify-end gap-3 pt-2">
              <button
                type="button"
                onClick={() => setDocToDelete(null)}
                disabled={isDeleting}
                className="px-3.5 py-1.5 text-xs font-medium text-slate-300 hover:text-white bg-slate-800/80 hover:bg-slate-800 rounded-xl transition-colors cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmDelete}
                disabled={isDeleting}
                className="px-3.5 py-1.5 text-xs font-medium text-white bg-rose-600 hover:bg-rose-500 rounded-xl transition-colors cursor-pointer disabled:opacity-50"
              >
                {isDeleting ? 'Deleting...' : 'Delete'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
