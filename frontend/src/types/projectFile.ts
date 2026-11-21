export interface ProjectFileUploader {
  id: string;
  name: string;
  email: string;
}

export interface ProjectFile {
  id: string;
  project: string;
  uploader: ProjectFileUploader;
  file_name: string;
  file_type: string;
  file_size: number;
  created_at: string;
  file_url?: string;
}

export interface ProjectFileUploadProgress {
  loaded: number;
  total: number;
}
