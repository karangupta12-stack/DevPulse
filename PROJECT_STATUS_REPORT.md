# ProjectOS — Comprehensive Codebase Status Report

**Generated At:** 2026-10-17  
**Project Root:** `c:\Users\Karan\Desktop\projectos`  
**Stack:** Django REST Framework (Backend) + React TypeScript Vite Tailwind (Frontend)

---

## 1. Backend (Django)

### 1.1 Models & Fields

#### **App: `core`** ([`core/models.py`](file:///c:/Users/Karan/Desktop/projectos/core/models.py))

* **`BaseModel`** *(Abstract Base Class)*
  | Field | Type | Attributes / Constraints |
  | :--- | :--- | :--- |
  | `id` | `UUIDField` | `primary_key=True`, `default=uuid.uuid4`, `editable=False` |
  | `created_at` | `DateTimeField` | `auto_now_add=True` |
  | `updated_at` | `DateTimeField` | `auto_now=True` |

---

#### **App: `users`** ([`users/models.py`](file:///c:/Users/Karan/Desktop/projectos/users/models.py))

* **`User`** *(Inherits `AbstractUser`, `BaseModel`)*
  | Field | Type | Attributes / Constraints |
  | :--- | :--- | :--- |
  | `id` | `UUIDField` | `primary_key=True`, `default=uuid.uuid4`, `editable=False` |
  | `email` | `EmailField` | `unique=True` (*USERNAME_FIELD*) |
  | `name` | `CharField` | `max_length=200` (*REQUIRED_FIELDS*) |
  | `avatar` | `URLField` | `blank=True` |
  | `is_google_auth` | `BooleanField` | `default=False` |
  | `password` | `CharField` | Inherited from `AbstractUser` |
  | `last_login` | `DateTimeField` | Inherited from `AbstractUser`, `null=True`, `blank=True` |
  | `is_superuser` | `BooleanField` | Inherited from `AbstractUser`, `default=False` |
  | `first_name` | `CharField` | Inherited from `AbstractUser`, `blank=True` |
  | `last_name` | `CharField` | Inherited from `AbstractUser`, `blank=True` |
  | `is_staff` | `BooleanField` | Inherited from `AbstractUser`, `default=False` |
  | `is_active` | `BooleanField` | Inherited from `AbstractUser`, `default=True` |
  | `date_joined` | `DateTimeField` | Inherited from `AbstractUser` |
  | `groups` | `ManyToManyField` | Target: `auth.Group`, `blank=True` |
  | `user_permissions` | `ManyToManyField` | Target: `auth.Permission`, `blank=True` |
  | `created_at` | `DateTimeField` | `auto_now_add=True` |
  | `updated_at` | `DateTimeField` | `auto_now=True` |

---

#### **App: `workspaces`** ([`workspaces/models.py`](file:///c:/Users/Karan/Desktop/projectos/workspaces/models.py))

* **`Workspace`** *(Inherits `BaseModel`)*
  | Field | Type | Attributes / Constraints |
  | :--- | :--- | :--- |
  | `id` | `UUIDField` | `primary_key=True`, `default=uuid.uuid4`, `editable=False` |
  | `name` | `CharField` | `max_length=100` |
  | `slug` | `SlugField` | `max_length=140`, `unique=True`, `db_index=True` |
  | `owner` | `ForeignKey` | Target: `User`, `on_delete=CASCADE`, `related_name="workspaces"` |
  | `created_at` | `DateTimeField` | `auto_now_add=True` |
  | `updated_at` | `DateTimeField` | `auto_now=True` |

* **`Project`** *(Inherits `BaseModel`)*
  | Field | Type | Attributes / Constraints |
  | :--- | :--- | :--- |
  | `id` | `UUIDField` | `primary_key=True`, `default=uuid.uuid4`, `editable=False` |
  | `workspace` | `ForeignKey` | Target: `Workspace`, `on_delete=CASCADE`, `related_name="projects"` |
  | `name` | `CharField` | `max_length=100` |
  | `description` | `TextField` | `blank=True`, `default=""` |
  | `created_at` | `DateTimeField` | `auto_now_add=True` |
  | `updated_at` | `DateTimeField` | `auto_now=True` |

* **`Task`** *(Inherits `BaseModel`)*
  | Field | Type | Attributes / Constraints |
  | :--- | :--- | :--- |
  | `id` | `UUIDField` | `primary_key=True`, `default=uuid.uuid4`, `editable=False` |
  | `project` | `ForeignKey` | Target: `Project`, `on_delete=CASCADE`, `related_name="tasks"` |
  | `title` | `CharField` | `max_length=200` |
  | `description` | `TextField` | `blank=True`, `default=""` |
  | `status` | `CharField` | `max_length=20`, Choices: `TODO`, `IN_PROGRESS`, `REVIEW`, `DONE`, default `TODO`, `db_index=True` |
  | `priority` | `CharField` | `max_length=20`, Choices: `LOW`, `MEDIUM`, `HIGH`, `URGENT`, default `MEDIUM`, `db_index=True` |
  | `assignee` | `ForeignKey` | Target: `User`, `null=True`, `blank=True`, `on_delete=SET_NULL`, `related_name="assigned_tasks"` |
  | `due_date` | `DateField` | `null=True`, `blank=True` |
  | `created_at` | `DateTimeField` | `auto_now_add=True` |
  | `updated_at` | `DateTimeField` | `auto_now=True` |

* **`WorkspaceMembership`** *(Inherits `BaseModel`)*
  | Field | Type | Attributes / Constraints |
  | :--- | :--- | :--- |
  | `id` | `UUIDField` | `primary_key=True`, `default=uuid.uuid4`, `editable=False` |
  | `workspace` | `ForeignKey` | Target: `Workspace`, `on_delete=CASCADE`, `related_name="memberships"` |
  | `user` | `ForeignKey` | Target: `User`, `on_delete=CASCADE`, `related_name="workspace_memberships"` |
  | `role` | `CharField` | `max_length=20`, Choices: `OWNER`, `ADMIN`, `MEMBER`, `VIEWER`, default `MEMBER`, `db_index=True` |
  | `created_at` | `DateTimeField` | `auto_now_add=True` |
  | `updated_at` | `DateTimeField` | `auto_now=True` |
  | **Constraint** | `UniqueConstraint` | `fields=["workspace", "user"]`, name: `unique_workspace_membership` |

* **`WorkspaceInvitation`** *(Inherits `BaseModel`)*
  | Field | Type | Attributes / Constraints |
  | :--- | :--- | :--- |
  | `id` | `UUIDField` | `primary_key=True`, `default=uuid.uuid4`, `editable=False` |
  | `workspace` | `ForeignKey` | Target: `Workspace`, `on_delete=CASCADE`, `related_name="invitations"` |
  | `email` | `EmailField` | Recipient email |
  | `role` | `CharField` | `max_length=20`, Choices: `OWNER`, `ADMIN`, `MEMBER`, `VIEWER`, default `MEMBER` |
  | `invited_by` | `ForeignKey` | Target: `User`, `on_delete=CASCADE`, `related_name="sent_invitations"` |
  | `status` | `CharField` | `max_length=20`, Choices: `PENDING`, `ACCEPTED`, `REJECTED`, `EXPIRED`, default `PENDING`, `db_index=True` |
  | `expires_at` | `DateTimeField` | Expiration timestamp |
  | `created_at` | `DateTimeField` | `auto_now_add=True` |
  | `updated_at` | `DateTimeField` | `auto_now=True` |

* **`Document`** *(Inherits `BaseModel`)*
  | Field | Type | Attributes / Constraints |
  | :--- | :--- | :--- |
  | `id` | `UUIDField` | `primary_key=True`, `default=uuid.uuid4`, `editable=False` |
  | `project` | `ForeignKey` | Target: `Project`, `on_delete=CASCADE`, `related_name="documents"` |
  | `title` | `CharField` | `max_length=200` |
  | `content` | `TextField` | `blank=True`, `default=""` |
  | `created_by` | `ForeignKey` | Target: `User`, `null=True`, `blank=True`, `on_delete=SET_NULL`, `related_name="created_documents"` |
  | `created_at` | `DateTimeField` | `auto_now_add=True` |
  | `updated_at` | `DateTimeField` | `auto_now=True` |

---

### 1.2 API Endpoints

#### **Authentication & Current User** ([`users/urls.py`](file:///c:/Users/Karan/Desktop/projectos/users/urls.py))
| Method | Endpoint | View Name | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/auth/register/` | `RegisterView` | Register a new user account |
| `POST` | `/api/auth/login/` | `LoginView` | Obtain JWT access and refresh tokens |
| `POST` | `/api/auth/refresh/` | `TokenRefreshView` | Refresh JWT access token |
| `POST` | `/api/auth/logout/` | `LogoutView` | Blacklist refresh token & logout |
| `GET` | `/api/me/` | `UserMeView` | Fetch current authenticated user profile |
| `PATCH` | `/api/me/` | `UserMeView` | Update current user profile (name, avatar) |

#### **Workspaces** ([`workspaces/urls.py`](file:///c:/Users/Karan/Desktop/projectos/workspaces/urls.py))
| Method | Endpoint | View Name | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/workspaces/` | `WorkspaceViewSet (list)` | List user's workspaces |
| `POST` | `/api/workspaces/` | `WorkspaceViewSet (create)` | Create a new workspace |
| `GET` | `/api/workspaces/<uuid:id>/` | `WorkspaceViewSet (retrieve)` | Get workspace details |
| `PUT` | `/api/workspaces/<uuid:id>/` | `WorkspaceViewSet (update)` | Full update workspace |
| `PATCH` | `/api/workspaces/<uuid:id>/` | `WorkspaceViewSet (partial_update)` | Partial update workspace |
| `DELETE` | `/api/workspaces/<uuid:id>/` | `WorkspaceViewSet (destroy)` | Delete workspace |

#### **Team Members & Invitations** ([`workspaces/urls.py`](file:///c:/Users/Karan/Desktop/projectos/workspaces/urls.py))
| Method | Endpoint | View Name | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/workspaces/<uuid:workspace_id>/members/` | `WorkspaceMemberListAPIView` | List all members in workspace |
| `GET` | `/api/workspaces/<uuid:workspace_id>/invitations/` | `WorkspaceInvitationListCreateAPIView` | List pending invitations for workspace |
| `POST` | `/api/workspaces/<uuid:workspace_id>/invitations/` | `WorkspaceInvitationListCreateAPIView` | Invite new member to workspace |
| `GET` | `/api/members/<uuid:pk>/` | `WorkspaceMemberDetailAPIView` | Retrieve single membership |
| `PATCH` | `/api/members/<uuid:pk>/` | `WorkspaceMemberDetailAPIView` | Update member role |
| `DELETE` | `/api/members/<uuid:pk>/` | `WorkspaceMemberDetailAPIView` | Remove member from workspace |
| `POST` | `/api/invitations/<uuid:pk>/accept/` | `AcceptInvitationAPIView` | Accept workspace invitation |
| `POST` | `/api/invitations/<uuid:pk>/reject/` | `RejectInvitationAPIView` | Reject workspace invitation |
| `GET` | `/api/invitations/<uuid:pk>/` | `WorkspaceInvitationDetailView` | Retrieve invitation detail |
| `DELETE` | `/api/invitations/<uuid:pk>/` | `WorkspaceInvitationDetailView` | Cancel / revoke invitation |
| `GET` | `/api/invitations/` | `UserInvitationListView` | List invitations for logged-in user |

#### **Projects** ([`workspaces/urls.py`](file:///c:/Users/Karan/Desktop/projectos/workspaces/urls.py))
| Method | Endpoint | View Name | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/workspaces/<uuid:workspace_id>/projects/` | `WorkspaceProjectListCreateView` | List projects in workspace |
| `POST` | `/api/workspaces/<uuid:workspace_id>/projects/` | `WorkspaceProjectListCreateView` | Create new project in workspace |
| `GET` | `/api/projects/<uuid:pk>/` | `ProjectDetailView` | Retrieve project details |
| `PATCH` | `/api/projects/<uuid:pk>/` | `ProjectDetailView` | Update project name / description |
| `DELETE` | `/api/projects/<uuid:pk>/` | `ProjectDetailView` | Delete project |

#### **Tasks** ([`workspaces/urls.py`](file:///c:/Users/Karan/Desktop/projectos/workspaces/urls.py))
| Method | Endpoint | View Name | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/projects/<uuid:project_id>/tasks/` | `ProjectTaskListCreateView` | List tasks in project |
| `POST` | `/api/projects/<uuid:project_id>/tasks/` | `ProjectTaskListCreateView` | Create task in project |
| `GET` | `/api/tasks/<uuid:pk>/` | `TaskDetailView` | Retrieve task details |
| `PATCH` | `/api/tasks/<uuid:pk>/` | `TaskDetailView` | Update task fields (status, priority, etc.) |
| `DELETE` | `/api/tasks/<uuid:pk>/` | `TaskDetailView` | Delete task |

#### **Documents / Markdown** ([`workspaces/urls.py`](file:///c:/Users/Karan/Desktop/projectos/workspaces/urls.py))
| Method | Endpoint | View Name | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/projects/<uuid:project_id>/documents/` | `ProjectDocumentListCreateView` | List documents in project |
| `POST` | `/api/projects/<uuid:project_id>/documents/` | `ProjectDocumentListCreateView` | Create new document in project |
| `GET` | `/api/documents/<uuid:pk>/` | `DocumentDetailView` | Retrieve document |
| `PATCH` | `/api/documents/<uuid:pk>/` | `DocumentDetailView` | Update document title / content |
| `DELETE` | `/api/documents/<uuid:pk>/` | `DocumentDetailView` | Delete document |

---

### 1.3 Applied Migrations

* **App `users`**
  1. [`users/migrations/0001_initial.py`](file:///c:/Users/Karan/Desktop/projectos/users/migrations/0001_initial.py) — Defines custom `User` model with UUID PK, email, name, avatar, google auth.
* **App `workspaces`**
  1. [`workspaces/migrations/0001_initial.py`](file:///c:/Users/Karan/Desktop/projectos/workspaces/migrations/0001_initial.py) — Defines `Workspace` and `Project` models.
  2. [`workspaces/migrations/0002_task.py`](file:///c:/Users/Karan/Desktop/projectos/workspaces/migrations/0002_task.py) — Defines `Task` model (status, priority, assignee, due_date).
  3. [`workspaces/migrations/0003_workspaceinvitation_workspacemembership.py`](file:///c:/Users/Karan/Desktop/projectos/workspaces/migrations/0003_workspaceinvitation_workspacemembership.py) — Defines `WorkspaceMembership` (RBAC) and `WorkspaceInvitation` models.
  4. [`workspaces/migrations/0004_document.py`](file:///c:/Users/Karan/Desktop/projectos/workspaces/migrations/0004_document.py) — Defines `Document` model (Markdown documentation).

---

## 2. Frontend (React + Vite + TypeScript)

### 2.1 Pages in `src/pages/` ([`frontend/src/pages/`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/pages/))
| File Name | Purpose / Route |
| :--- | :--- |
| [`Dashboard.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/pages/Dashboard.tsx) | Main dashboard overview (metrics, recent tasks, quick actions) |
| [`Docs.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/pages/Docs.tsx) | Project documentation hub with split document view / full editor modal |
| [`Login.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/pages/Login.tsx) | User login page (email/password authentication) |
| [`Placeholder.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/pages/Placeholder.tsx) | Fallback placeholder page for under-construction routes |
| [`Projects.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/pages/Projects.tsx) | Workspace projects list & Kanban task board view |
| [`Register.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/pages/Register.tsx) | User registration page |
| [`Settings.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/pages/Settings.tsx) | Workspace settings (general settings + members list, invite, roles) |

### 2.2 Components in `src/components/` ([`frontend/src/components/`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/))
| Component File | Role / Responsibility |
| :--- | :--- |
| [`AppLayout.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/AppLayout.tsx) | Main layout shell with sidebar, topbar, workspace switcher, and user menu |
| [`CreateWorkspaceModal.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/CreateWorkspaceModal.tsx) | Modal to create a new workspace |
| [`DocumentEditor.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/DocumentEditor.tsx) | Markdown editor with live preview, toolbar actions, edit/save states |
| [`InviteMemberModal.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/InviteMemberModal.tsx) | Modal to invite a team member with role selection |
| [`MarkdownRenderer.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/MarkdownRenderer.tsx) | Styled markdown content display component |
| [`ProjectCard.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/ProjectCard.tsx) | Card representing a single project in workspace overview |
| [`ProjectDocs.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/ProjectDocs.tsx) | Document list view, selection sidebar, and document viewer within projects |
| [`ProjectModal.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/ProjectModal.tsx) | Modal to create or edit project details |
| [`ProtectedRoute.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/ProtectedRoute.tsx) | Guard ensuring user is authenticated before viewing route |
| [`PublicRoute.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/PublicRoute.tsx) | Guard redirecting authenticated users away from login/register |
| [`TaskBoard.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/TaskBoard.tsx) | Kanban board with column status filtering & drag/drop support |
| [`TaskCard.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/TaskCard.tsx) | Card representing a single task inside Kanban column |
| [`TaskModal.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/TaskModal.tsx) | Modal to create or edit a task |
| [`WorkspaceSwitcher.tsx`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/components/WorkspaceSwitcher.tsx) | Dropdown selector to switch between active workspaces |

### 2.3 API Files in `src/api/` ([`frontend/src/api/`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/api/))
| File Name | Endpoints Covered |
| :--- | :--- |
| [`axios.ts`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/api/axios.ts) | Axios client instance with JWT auto-refresh interceptors & error handling |
| [`documents.ts`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/api/documents.ts) | Document CRUD API methods (`list`, `create`, `get`, `update`, `delete`) |
| [`members.ts`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/api/members.ts) | Member & Invitation API methods (`listMembers`, `invite`, `changeRole`, `removeMember`, `accept`, `reject`) |
| [`projects.ts`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/api/projects.ts) | Project CRUD API methods (`list`, `create`, `get`, `update`, `delete`) |
| [`tasks.ts`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/api/tasks.ts) | Task CRUD API methods (`list`, `create`, `update`, `delete`) |
| [`workspaces.ts`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/api/workspaces.ts) | Workspace API methods (`list`, `create`, `get`, `update`, `delete`) |

### 2.4 Types in `src/types/` ([`frontend/src/types/`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/types/))
| File Name | TypeScript Definitions Exported |
| :--- | :--- |
| [`auth.ts`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/types/auth.ts) | `User`, `LoginCredentials`, `RegisterCredentials`, `AuthResponse` |
| [`document.ts`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/types/document.ts) | `Document`, `DocumentCreatePayload`, `DocumentUpdatePayload` |
| [`membership.ts`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/types/membership.ts) | `WorkspaceRole`, `WorkspaceMember`, `WorkspaceInvitation`, `InviteMemberPayload` |
| [`task.ts`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/types/task.ts) | `TaskStatus`, `TaskPriority`, `Task`, `TaskCreatePayload`, `TaskUpdatePayload` |
| [`workspace.ts`](file:///c:/Users/Karan/Desktop/projectos/frontend/src/types/workspace.ts) | `Workspace`, `Project`, `WorkspaceCreatePayload`, `ProjectCreatePayload` |
