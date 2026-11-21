import React, { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import {
  AlertCircle,
  Check,
  Download,
  File,
  FileImage,
  FileText,
  Loader2,
  Trash2,
  UploadCloud,
  X,
} from 'lucide-react';
import * as filesApi from '../api/files';
import { useAuth } from '../context/AuthContext';
import type { WorkspaceRole } from '../types/membership';
import type {
  ProjectFile as ProjectFileRecord,
  ProjectFileUploadProgress,
} from '../types/projectFile';
import type { Project } from '../types/workspace';

interface ProjectFileStorageProps {
  project: Project;
  role: WorkspaceRole | null;
}

const MAX_FILE_SIZE = 50 * 1024 * 1024;
const ACCEPTED_TYPES = '.jpg,.jpeg,.png,.gif,.webp,.pdf,.txt,.csv';

const errorMessage = (error: unknown): string => {
  if (axios.isAxiosError(error)) {
    const data = error.response?.data as { detail?: unknown } | undefined;
    if (typeof data?.detail === 'string') return data.detail;
    if (error.response?.status === 413) return 'Files must be 50 MB or smaller.';
  }
  return error instanceof Error ? error.message : 'File storage request failed.';
};

const formatFileSize = (bytes: number): string => {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
};

const fileIcon = (fileType: string) => {
  if (fileType.startsWith('image/')) return FileImage;
  if (fileType === 'application/pdf' || fileType.startsWith('text/')) return FileText;
  return File;
};

export const ProjectFileStorage: React.FC<ProjectFileStorageProps> = ({
  project,
  role,
}) => {
  const { user } = useAuth();
  const inputRef = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<ProjectFileRecord[]>([]);
  const [selectedFile, setSelectedFile] = useState<ProjectFileRecord | null>(null);
  const [previewError, setPreviewError] = useState(false);
  const [fileToDelete, setFileToDelete] = useState<ProjectFileRecord | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isUploading, setIsUploading] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [progress, setProgress] = useState<ProjectFileUploadProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const canUpload = role === 'OWNER' || role === 'ADMIN' || role === 'MEMBER';

  const loadFiles = useCallback(async () => {
    setError(null);
    setIsLoading(true);
    try {
      setFiles(await filesApi.getProjectFiles(project.id));
    } catch (reason: unknown) {
      setError(errorMessage(reason));
    } finally {
      setIsLoading(false);
    }
  }, [project.id]);

  useEffect(() => {
    Promise.resolve().then(() => loadFiles());
  }, [loadFiles]);

  const handleUpload = async (file?: File) => {
    if (!file || isUploading) return;
    setError(null);
    setNotice(null);
    setProgress({ loaded: 0, total: file.size });
    if (file.size > MAX_FILE_SIZE) {
      setError('Files must be 50 MB or smaller.');
      setProgress(null);
      if (inputRef.current) inputRef.current.value = '';
      return;
    }

    setIsUploading(true);
    try {
      const uploaded = await filesApi.uploadProjectFile(
        project.id,
        file,
        setProgress
      );
      setFiles((current) => [uploaded, ...current]);
      setNotice(`${uploaded.file_name} uploaded successfully.`);
    } catch (reason: unknown) {
      setError(errorMessage(reason));
    } finally {
      setIsUploading(false);
      setProgress(null);
      if (inputRef.current) inputRef.current.value = '';
    }
  };

  const handleSelectFile = async (file: ProjectFileRecord) => {
    setError(null);
    setPreviewError(false);
    try {
      setSelectedFile(await filesApi.getProjectFile(file.id));
    } catch (reason: unknown) {
      setError(errorMessage(reason));
    }
  };

  const mayDelete = (file: ProjectFileRecord): boolean =>
    role === 'OWNER' ||
    role === 'ADMIN' ||
    (role === 'MEMBER' && file.uploader.id === user?.id);

  const handleDelete = async () => {
    if (!fileToDelete) return;
    setError(null);
    setIsDeleting(true);
    try {
      await filesApi.deleteProjectFile(fileToDelete.id);
      setFiles((current) =>
        current.filter((file) => file.id !== fileToDelete.id)
      );
      if (selectedFile?.id === fileToDelete.id) setSelectedFile(null);
      setNotice(`${fileToDelete.file_name} deleted.`);
      setFileToDelete(null);
    } catch (reason: unknown) {
      setError(errorMessage(reason));
    } finally {
      setIsDeleting(false);
    }
  };

  const uploadPercent =
    progress && progress.total > 0
      ? Math.min(100, Math.round((progress.loaded / progress.total) * 100))
      : 0;

  return (
    <section className="space-y-5" aria-labelledby="project-file-storage-title">
      <header className="flex flex-col gap-1 border-b border-slate-800/80 pb-4">
        <div className="flex items-center gap-2">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-indigo-500/30 bg-indigo-600/20 text-indigo-400">
            <File className="h-4 w-4" />
          </div>
          <h3
            id="project-file-storage-title"
            className="text-base font-bold tracking-tight text-white"
          >
            File Storage
          </h3>
          <span className="rounded-full border border-slate-700 bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
            {files.length}
          </span>
        </div>
        <p className="text-xs text-slate-400">
          Private project files for {project.name}. Maximum file size: 50 MB.
        </p>
      </header>

      {error && (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-xl border border-rose-500/20 bg-rose-500/10 p-3 text-xs text-rose-300"
        >
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
          <button
            type="button"
            onClick={loadFiles}
            className="ml-auto underline hover:text-white"
          >
            Retry
          </button>
          <button
            type="button"
            aria-label="Dismiss error"
            onClick={() => setError(null)}
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}
      {notice && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-xl border border-emerald-500/20 bg-emerald-500/10 p-3 text-xs text-emerald-300"
        >
          <Check className="h-4 w-4 shrink-0" />
          <span>{notice}</span>
          <button
            type="button"
            aria-label="Dismiss notice"
            onClick={() => setNotice(null)}
            className="ml-auto"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {canUpload && (
        <div
          onDragOver={(event) => {
            event.preventDefault();
            setIsDragging(true);
          }}
          onDragLeave={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
              setIsDragging(false);
            }
          }}
          onDrop={(event) => {
            event.preventDefault();
            setIsDragging(false);
            void handleUpload(event.dataTransfer.files[0]);
          }}
          className={`rounded-2xl border border-dashed p-6 text-center transition-colors ${
            isDragging
              ? 'border-indigo-400 bg-indigo-500/10'
              : 'border-slate-700 bg-[#0c101c]'
          }`}
        >
          <input
            ref={inputRef}
            type="file"
            accept={ACCEPTED_TYPES}
            className="hidden"
            aria-label="Choose a file to upload"
            disabled={isUploading}
            onChange={(event) => void handleUpload(event.target.files?.[0])}
          />
          <UploadCloud className="mx-auto h-7 w-7 text-indigo-400" />
          <p className="mt-2 text-sm font-medium text-slate-200">
            {isDragging ? 'Drop file to upload' : 'Drag a file here to upload'}
          </p>
          <p className="mt-1 text-xs text-slate-500">
            JPG, PNG, GIF, WebP, PDF, TXT, CSV · Up to 50 MB
          </p>
          <button
            type="button"
            disabled={isUploading}
            onClick={() => inputRef.current?.click()}
            className="mt-3 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            Choose file
          </button>
          {isUploading && (
            <div className="mx-auto mt-4 max-w-md text-left">
              <div className="mb-1 flex items-center justify-between text-[11px] text-slate-400">
                <span className="inline-flex items-center gap-1.5">
                  <Loader2 className="h-3 w-3 animate-spin" /> Uploading...
                </span>
                <span>{uploadPercent}%</span>
              </div>
              <div
                role="progressbar"
                aria-label="Upload progress"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={uploadPercent}
                className="h-1.5 overflow-hidden rounded-full bg-slate-800"
              >
                <div
                  className="h-full rounded-full bg-indigo-500 transition-all"
                  style={{ width: `${uploadPercent}%` }}
                />
              </div>
            </div>
          )}
        </div>
      )}

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.2fr)_minmax(280px,0.8fr)]">
        <section className="overflow-hidden rounded-xl border border-slate-800 bg-[#0c101c]">
          <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
            <h4 className="text-xs font-semibold text-slate-200">Project files</h4>
            {!canUpload && (
              <span className="text-[10px] text-slate-500">Read-only access</span>
            )}
          </div>

          {isLoading ? (
            <div className="flex min-h-40 items-center justify-center gap-2 text-xs text-slate-400">
              <Loader2 className="h-4 w-4 animate-spin text-indigo-400" />
              Loading project files...
            </div>
          ) : files.length === 0 ? (
            <div className="flex min-h-40 flex-col items-center justify-center px-4 text-center">
              <File className="h-6 w-6 text-slate-600" />
              <p className="mt-2 text-xs font-medium text-slate-300">
                No files uploaded yet
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                {canUpload
                  ? 'Upload a project file to share it with your team.'
                  : 'Files shared with this project will appear here.'}
              </p>
            </div>
          ) : (
            <ul className="divide-y divide-slate-800/80">
              {files.map((file) => {
                const Icon = fileIcon(file.file_type);
                return (
                  <li
                    key={file.id}
                    className={`flex items-center gap-3 px-4 py-3 ${
                      selectedFile?.id === file.id ? 'bg-indigo-500/5' : ''
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => void handleSelectFile(file)}
                      className="flex min-w-0 flex-1 items-center gap-3 text-left"
                    >
                      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-slate-700 bg-slate-900 text-indigo-300">
                        <Icon className="h-4 w-4" />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-xs font-medium text-slate-200">
                          {file.file_name}
                        </span>
                        <span className="mt-1 block truncate text-[10px] text-slate-500">
                          {file.file_type} · {formatFileSize(file.file_size)} ·{' '}
                          {file.uploader.name}
                        </span>
                      </span>
                    </button>
                    {mayDelete(file) && (
                      <button
                        type="button"
                        aria-label={`Delete ${file.file_name}`}
                        onClick={() => setFileToDelete(file)}
                        className="rounded-lg p-2 text-slate-500 hover:bg-rose-500/10 hover:text-rose-300"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="min-h-48 rounded-xl border border-slate-800 bg-[#0c101c] p-4">
          <h4 className="text-xs font-semibold text-slate-200">Preview</h4>
          {!selectedFile ? (
            <div className="flex min-h-36 flex-col items-center justify-center text-center text-xs text-slate-500">
              <FileImage className="mb-2 h-6 w-6" />
              Select a file to preview or open it.
            </div>
          ) : !selectedFile.file_url ? (
            <div role="alert" className="mt-4 text-xs text-rose-300">
              A secure file link is unavailable.
            </div>
          ) : (
            <div className="mt-3 space-y-3">
              {selectedFile.file_type.startsWith('image/') && !previewError && (
                <a
                  href={selectedFile.file_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={`Open image ${selectedFile.file_name}`}
                  className="block overflow-hidden rounded-lg border border-slate-800 bg-slate-950"
                >
                  <img
                    src={selectedFile.file_url}
                    alt={selectedFile.file_name}
                    className="max-h-72 w-full object-contain"
                    loading="eager"
                    decoding="async"
                    onError={() => setPreviewError(true)}
                  />
                </a>
              )}
              {selectedFile.file_type.startsWith('image/') && previewError && (
                <div
                  role="alert"
                  className="rounded-lg border border-amber-500/20 bg-amber-500/10 p-3 text-xs text-amber-200"
                >
                  Image preview could not be loaded. Use Open file to try again.
                </div>
              )}
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="truncate text-xs font-medium text-white">
                    {selectedFile.file_name}
                  </p>
                  <p className="mt-1 text-[10px] text-slate-500">
                    {selectedFile.file_type} · {formatFileSize(selectedFile.file_size)}
                  </p>
                </div>
                <a
                  href={selectedFile.file_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 py-2 text-[11px] text-slate-200 hover:bg-slate-800"
                >
                  <Download className="h-3.5 w-3.5" />
                  Open file
                </a>
              </div>
            </div>
          )}
        </section>
      </div>

      {fileToDelete && (
        <div
          className="fixed inset-0 z-30 flex items-center justify-center bg-black/70 p-4"
          role="presentation"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-file-title"
            className="w-full max-w-md rounded-2xl border border-slate-700 bg-[#111625] p-5 shadow-2xl"
          >
            <h4 id="delete-file-title" className="text-sm font-semibold text-white">
              Delete this file?
            </h4>
            <p className="mt-2 break-all text-xs text-slate-400">
              {fileToDelete.file_name} will be permanently removed from this project.
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                disabled={isDeleting}
                onClick={() => setFileToDelete(null)}
                className="rounded-lg border border-slate-700 px-3 py-2 text-xs text-slate-300 hover:bg-slate-800 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isDeleting}
                onClick={() => void handleDelete()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3 py-2 text-xs font-medium text-white hover:bg-rose-500 disabled:opacity-50"
              >
                {isDeleting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Delete file
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
};
