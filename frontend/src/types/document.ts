export interface DocumentAuthor {
  id: string;
  name: string;
  email: string;
  avatar?: string;
}

export interface Document {
  id: string;
  project: string;
  title: string;
  content: string;
  created_by?: string;
  created_by_detail?: DocumentAuthor;
  created_at: string;
  updated_at: string;
}

export interface CreateDocumentPayload {
  title: string;
  content?: string;
}

export interface UpdateDocumentPayload {
  title?: string;
  content?: string;
}
