import time
import uuid

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

import datetime
from django.db import IntegrityError
from django.utils import timezone
from .models import (
    Document,
    Project,
    Task,
    Workspace,
    WorkspaceInvitation,
    WorkspaceMembership,
)

User = get_user_model()


class WorkspaceAndProjectAPITests(APITestCase):


    def setUp(self):
        self.user1 = User.objects.create_user(
            email="user1@projectos.io",
            name="User One",
            password="Password123!",
        )
        self.user2 = User.objects.create_user(
            email="user2@projectos.io",
            name="User Two",
            password="Password123!",
        )

        self.workspace_list_url = reverse("workspace-list")

    def test_authenticated_user_can_create_workspace(self):
        self.client.force_authenticate(user=self.user1)
        response = self.client.post(
            self.workspace_list_url,
            {"name": "Frontend Team"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["name"], "Frontend Team")
        self.assertEqual(response.data["slug"], "frontend-team")
        self.assertEqual(str(response.data["owner"]), str(self.user1.id))
        self.assertTrue(Workspace.objects.filter(id=response.data["id"]).exists())

    def test_unauthenticated_user_cannot_access_workspace_apis(self):
        # List workspaces
        res_list = self.client.get(self.workspace_list_url)
        self.assertEqual(res_list.status_code, status.HTTP_401_UNAUTHORIZED)

        # Create workspace
        res_create = self.client.post(
            self.workspace_list_url,
            {"name": "Secret Workspace"},
            format="json",
        )
        self.assertEqual(res_create.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_workspace_owner_can_update_and_delete_workspace(self):
        workspace = Workspace.objects.create(name="Dev Ops", owner=self.user1)
        detail_url = reverse("workspace-detail", kwargs={"pk": workspace.id})

        self.client.force_authenticate(user=self.user1)

        # Update (PATCH)
        patch_res = self.client.patch(
            detail_url,
            {"name": "Platform Engineering"},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        workspace.refresh_from_db()
        self.assertEqual(workspace.name, "Platform Engineering")

        # Delete (DELETE)
        del_res = self.client.delete(detail_url)
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Workspace.objects.filter(id=workspace.id).exists())

    def test_workspace_role_permissions_for_update_and_delete(self):
        workspace = Workspace.objects.create(name="RBAC Workspace", owner=self.user1)
        detail_url = reverse("workspace-detail", kwargs={"pk": workspace.id})

        admin_user = User.objects.create_user(
            email="ws_admin@projectos.io",
            name="WS Admin",
            password="Password123!",
        )
        member_user = User.objects.create_user(
            email="ws_member@projectos.io",
            name="WS Member",
            password="Password123!",
        )
        viewer_user = User.objects.create_user(
            email="ws_viewer@projectos.io",
            name="WS Viewer",
            password="Password123!",
        )

        WorkspaceMembership.objects.create(workspace=workspace, user=admin_user, role=WorkspaceMembership.RoleChoices.ADMIN)
        WorkspaceMembership.objects.create(workspace=workspace, user=member_user, role=WorkspaceMembership.RoleChoices.MEMBER)
        WorkspaceMembership.objects.create(workspace=workspace, user=viewer_user, role=WorkspaceMembership.RoleChoices.VIEWER)

        # Admin: can update, cannot delete
        self.client.force_authenticate(user=admin_user)
        patch_admin = self.client.patch(detail_url, {"name": "Admin Updated"}, format="json")
        self.assertEqual(patch_admin.status_code, status.HTTP_200_OK)
        del_admin = self.client.delete(detail_url)
        self.assertEqual(del_admin.status_code, status.HTTP_403_FORBIDDEN)

        # Member: cannot update, cannot delete
        self.client.force_authenticate(user=member_user)
        patch_member = self.client.patch(detail_url, {"name": "Member Updated"}, format="json")
        self.assertEqual(patch_member.status_code, status.HTTP_403_FORBIDDEN)
        del_member = self.client.delete(detail_url)
        self.assertEqual(del_member.status_code, status.HTTP_403_FORBIDDEN)

        # Viewer: cannot update, cannot delete
        self.client.force_authenticate(user=viewer_user)
        patch_viewer = self.client.patch(detail_url, {"name": "Viewer Updated"}, format="json")
        self.assertEqual(patch_viewer.status_code, status.HTTP_403_FORBIDDEN)
        del_viewer = self.client.delete(detail_url)
        self.assertEqual(del_viewer.status_code, status.HTTP_403_FORBIDDEN)

    def test_unauthorized_user_cannot_access_another_workspace(self):
        workspace = Workspace.objects.create(name="Private WS", owner=self.user1)
        detail_url = reverse("workspace-detail", kwargs={"pk": workspace.id})

        # User 2 tries to access User 1's workspace
        self.client.force_authenticate(user=self.user2)

        get_res = self.client.get(detail_url)
        self.assertEqual(get_res.status_code, status.HTTP_404_NOT_FOUND)

        patch_res = self.client.patch(
            detail_url,
            {"name": "Hijacked Workspace"},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_404_NOT_FOUND)

        del_res = self.client.delete(detail_url)
        self.assertEqual(del_res.status_code, status.HTTP_404_NOT_FOUND)

    def test_owner_can_create_project(self):
        workspace = Workspace.objects.create(name="Engineering", owner=self.user1)
        projects_url = reverse("workspace-projects", kwargs={"workspace_id": workspace.id})

        self.client.force_authenticate(user=self.user1)
        payload = {
            "name": "Auth Microservice",
            "description": "JWT authentication backend",
        }
        res = self.client.post(projects_url, payload, format="json")

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data["name"], "Auth Microservice")
        self.assertEqual(res.data["description"], "JWT authentication backend")
        self.assertEqual(str(res.data["workspace"]), str(workspace.id))

    def test_project_belongs_to_correct_workspace(self):
        workspace = Workspace.objects.create(name="Main Hub", owner=self.user1)
        project = Project.objects.create(
            workspace=workspace,
            name="Documentation Hub",
            description="Docs repository",
        )

        self.assertEqual(project.workspace, workspace)
        self.assertIn(project, workspace.projects.all())

    def test_unauthorized_user_cannot_access_another_workspaces_project(self):
        ws1 = Workspace.objects.create(name="User1 WS", owner=self.user1)
        project1 = Project.objects.create(workspace=ws1, name="Project 1")
        project_detail_url = reverse("project-detail", kwargs={"pk": project1.id})
        ws_projects_url = reverse("workspace-projects", kwargs={"workspace_id": ws1.id})

        # User 2 tries to list User 1's projects in workspace
        self.client.force_authenticate(user=self.user2)
        list_res = self.client.get(ws_projects_url)
        self.assertEqual(list_res.status_code, status.HTTP_404_NOT_FOUND)

        # User 2 tries to create project in User 1's workspace
        create_res = self.client.post(
            ws_projects_url,
            {"name": "Unauthorized Project"},
            format="json",
        )
        self.assertEqual(create_res.status_code, status.HTTP_404_NOT_FOUND)

        # User 2 tries to get, update, or delete User 1's project directly
        get_res = self.client.get(project_detail_url)
        self.assertEqual(get_res.status_code, status.HTTP_404_NOT_FOUND)

        patch_res = self.client.patch(
            project_detail_url,
            {"name": "Tampered Name"},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_404_NOT_FOUND)

        del_res = self.client.delete(project_detail_url)
        self.assertEqual(del_res.status_code, status.HTTP_404_NOT_FOUND)

    def test_invalid_input_returns_400(self):
        self.client.force_authenticate(user=self.user1)

        # Empty workspace name
        ws_res = self.client.post(
            self.workspace_list_url,
            {"name": "   "},
            format="json",
        )
        self.assertEqual(ws_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Create valid workspace for testing project input
        workspace = Workspace.objects.create(name="Valid WS", owner=self.user1)
        projects_url = reverse("workspace-projects", kwargs={"workspace_id": workspace.id})

        # Empty project name
        proj_res = self.client.post(
            projects_url,
            {"name": "   "},
            format="json",
        )
        self.assertEqual(proj_res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_owner_can_update_and_delete_project(self):
        workspace = Workspace.objects.create(name="Core WS", owner=self.user1)
        project = Project.objects.create(
            workspace=workspace,
            name="Initial Project",
            description="Initial desc",
        )
        project_detail_url = reverse("project-detail", kwargs={"pk": project.id})

        self.client.force_authenticate(user=self.user1)

        # Retrieve
        get_res = self.client.get(project_detail_url)
        self.assertEqual(get_res.status_code, status.HTTP_200_OK)
        self.assertEqual(get_res.data["name"], "Initial Project")

        # Update
        patch_res = self.client.patch(
            project_detail_url,
            {"name": "Renamed Project", "description": "Updated desc"},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        project.refresh_from_db()
        self.assertEqual(project.name, "Renamed Project")
        self.assertEqual(project.description, "Updated desc")

        # Delete
        del_res = self.client.delete(project_detail_url)
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Project.objects.filter(id=project.id).exists())


class WorkspaceProjectRBACAPITests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="project-owner@projectos.io",
            name="Project Owner",
            password="test-password",
        )
        self.admin = User.objects.create_user(
            email="project-admin@projectos.io",
            name="Project Admin",
            password="test-password",
        )
        self.member = User.objects.create_user(
            email="project-member@projectos.io",
            name="Project Member",
            password="test-password",
        )
        self.viewer = User.objects.create_user(
            email="project-viewer@projectos.io",
            name="Project Viewer",
            password="test-password",
        )
        self.outsider = User.objects.create_user(
            email="project-outsider@projectos.io",
            name="Project Outsider",
            password="test-password",
        )

        self.workspace = Workspace.objects.create(
            name="Project RBAC Workspace",
            owner=self.owner,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.admin,
            role=WorkspaceMembership.RoleChoices.ADMIN,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.member,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.viewer,
            role=WorkspaceMembership.RoleChoices.VIEWER,
        )
        self.project = Project.objects.create(
            workspace=self.workspace,
            name="Shared Project",
        )
        self.projects_url = reverse(
            "workspace-projects",
            kwargs={"workspace_id": self.workspace.id},
        )
        self.project_url = reverse(
            "project-detail",
            kwargs={"pk": self.project.id},
        )

    def test_all_workspace_roles_can_list_and_retrieve_projects(self):
        for user in [self.owner, self.admin, self.member, self.viewer]:
            with self.subTest(role=user.email):
                self.client.force_authenticate(user=user)
                list_response = self.client.get(self.projects_url)
                detail_response = self.client.get(self.project_url)

                self.assertEqual(list_response.status_code, status.HTTP_200_OK)
                self.assertEqual(len(list_response.data), 1)
                self.assertEqual(detail_response.status_code, status.HTTP_200_OK)
                self.assertEqual(detail_response.data["id"], str(self.project.id))

    def test_owner_admin_and_member_can_manage_projects(self):
        for user in [self.owner, self.admin, self.member]:
            with self.subTest(role=user.email):
                self.client.force_authenticate(user=user)
                create_response = self.client.post(
                    self.projects_url,
                    {"name": f"Created by {user.name}"},
                    format="json",
                )
                self.assertEqual(create_response.status_code, status.HTTP_201_CREATED)
                created_project_url = reverse(
                    "project-detail",
                    kwargs={"pk": create_response.data["id"]},
                )

                update_response = self.client.patch(
                    created_project_url,
                    {"name": f"Updated by {user.name}"},
                    format="json",
                )
                self.assertEqual(update_response.status_code, status.HTTP_200_OK)
                delete_response = self.client.delete(created_project_url)
                if user == self.member:
                    self.assertEqual(delete_response.status_code, status.HTTP_403_FORBIDDEN)
                else:
                    self.assertEqual(delete_response.status_code, status.HTTP_204_NO_CONTENT)

    def test_viewer_cannot_create_update_or_delete_projects(self):
        self.client.force_authenticate(user=self.viewer)

        create_response = self.client.post(
            self.projects_url,
            {"name": "Viewer Project"},
            format="json",
        )
        update_response = self.client.patch(
            self.project_url,
            {"name": "Changed by Viewer"},
            format="json",
        )
        delete_response = self.client.delete(self.project_url)

        self.assertEqual(create_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(update_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(delete_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(Project.objects.filter(id=self.project.id).exists())

    def test_nonmember_cannot_access_or_create_workspace_projects(self):
        self.client.force_authenticate(user=self.outsider)

        list_response = self.client.get(self.projects_url)
        create_response = self.client.post(
            self.projects_url,
            {"name": "Unauthorized Project"},
            format="json",
        )
        detail_response = self.client.get(self.project_url)
        update_response = self.client.patch(
            self.project_url,
            {"name": "Changed by Outsider"},
            format="json",
        )
        delete_response = self.client.delete(self.project_url)

        self.assertEqual(list_response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(create_response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(detail_response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(update_response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(delete_response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertTrue(Project.objects.filter(id=self.project.id).exists())


class TaskAPITests(APITestCase):

    def setUp(self):
        self.user1 = User.objects.create_user(
            email="owner@projectos.io",
            name="Owner User",
            password="Password123!",
        )
        self.user2 = User.objects.create_user(
            email="intruder@projectos.io",
            name="Intruder User",
            password="Password123!",
        )

        self.workspace = Workspace.objects.create(name="Team Workspace", owner=self.user1)
        self.project = Project.objects.create(
            workspace=self.workspace,
            name="Platform Project",
            description="Core platform",
        )
        self.project_tasks_url = reverse(
            "project-tasks", kwargs={"project_id": self.project.id}
        )

    def test_authenticated_owner_can_create_and_list_tasks(self):
        self.client.force_authenticate(user=self.user1)

        # Create Task (POST -> 201)
        payload = {
            "title": "Implement OAuth2",
            "description": "Add Google and GitHub OAuth",
            "status": "TODO",
            "priority": "HIGH",
            "due_date": "2026-10-01",
        }
        res = self.client.post(self.project_tasks_url, payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data["title"], "Implement OAuth2")
        self.assertEqual(res.data["status"], "TODO")
        self.assertEqual(res.data["priority"], "HIGH")
        self.assertEqual(res.data["due_date"], "2026-10-01")
        self.assertEqual(str(res.data["project"]), str(self.project.id))

        task_id = res.data["id"]

        # List Tasks (GET -> 200)
        list_res = self.client.get(self.project_tasks_url)
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_res.data), 1)
        self.assertEqual(list_res.data[0]["id"], task_id)

    def test_task_numbers_are_sequential_per_project_and_server_controlled(self):
        self.client.force_authenticate(user=self.user1)
        other_project = Project.objects.create(
            workspace=self.workspace,
            name="Other Project",
        )

        payload = {
            "title": "First task",
            "number": 99,
            "completed_at": "2026-01-01T00:00:00Z",
        }
        first_response = self.client.post(
            self.project_tasks_url, payload, format="json"
        )
        self.assertEqual(first_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(first_response.data["number"], 1)
        self.assertIsNone(first_response.data["completed_at"])

        task = Task.objects.get(pk=first_response.data["id"])
        task.number = 99
        task.save()
        task.refresh_from_db()
        self.assertEqual(task.number, 1)

        second_response = self.client.post(
            self.project_tasks_url, {"title": "Second task"}, format="json"
        )
        self.assertEqual(second_response.data["number"], 2)

        other_project_url = reverse(
            "project-tasks", kwargs={"project_id": other_project.id}
        )
        other_response = self.client.post(
            other_project_url, {"title": "Other project task"}, format="json"
        )
        self.assertEqual(other_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(other_response.data["number"], 1)

    def test_completed_at_tracks_status_transitions_and_is_server_controlled(self):
        self.client.force_authenticate(user=self.user1)
        create_response = self.client.post(
            self.project_tasks_url,
            {
                "title": "Completion lifecycle",
                "completed_at": "2000-01-01T00:00:00Z",
            },
            format="json",
        )
        self.assertEqual(create_response.status_code, status.HTTP_201_CREATED)
        task_id = create_response.data["id"]
        task_url = reverse("task-detail", kwargs={"pk": task_id})

        completed_response = self.client.patch(
            task_url,
            {
                "status": "DONE",
                "completed_at": "2000-01-01T00:00:00Z",
                "number": 900,
            },
            format="json",
        )
        self.assertEqual(completed_response.status_code, status.HTTP_200_OK)
        first_completed_at = completed_response.data["completed_at"]
        self.assertIsNotNone(first_completed_at)
        self.assertNotEqual(first_completed_at, "2000-01-01T00:00:00Z")
        self.assertEqual(completed_response.data["number"], 1)

        preserved_response = self.client.patch(
            task_url, {"title": "Edited while done"}, format="json"
        )
        self.assertEqual(preserved_response.status_code, status.HTTP_200_OK)
        self.assertEqual(preserved_response.data["completed_at"], first_completed_at)

        reopened_response = self.client.patch(
            task_url, {"status": "IN_PROGRESS"}, format="json"
        )
        self.assertEqual(reopened_response.status_code, status.HTTP_200_OK)
        self.assertIsNone(reopened_response.data["completed_at"])

        time.sleep(0.01)
        completed_again_response = self.client.patch(
            task_url, {"status": "DONE"}, format="json"
        )
        self.assertEqual(completed_again_response.status_code, status.HTTP_200_OK)
        self.assertGreater(
            completed_again_response.data["completed_at"], first_completed_at
        )

    def test_task_created_as_done_gets_completion_timestamp(self):
        self.client.force_authenticate(user=self.user1)
        response = self.client.post(
            self.project_tasks_url,
            {"title": "Already completed", "status": "DONE"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["status"], "DONE")
        self.assertIsNotNone(response.data["completed_at"])

    def test_project_task_access_follows_workspace_membership_roles(self):
        admin = User.objects.create_user(
            email="task_admin@projectos.io",
            name="Task Admin",
            password="testpass123",
        )
        member = User.objects.create_user(
            email="task_member@projectos.io",
            name="Task Member",
            password="testpass123",
        )
        viewer = User.objects.create_user(
            email="task_viewer@projectos.io",
            name="Task Viewer",
            password="testpass123",
        )
        for user, role in [
            (admin, WorkspaceMembership.RoleChoices.ADMIN),
            (member, WorkspaceMembership.RoleChoices.MEMBER),
            (viewer, WorkspaceMembership.RoleChoices.VIEWER),
        ]:
            WorkspaceMembership.objects.create(
                workspace=self.workspace,
                user=user,
                role=role,
            )

        task = Task.objects.create(project=self.project, title="Shared task")
        task_detail_url = reverse("task-detail", kwargs={"pk": task.id})

        for user in [self.user1, admin, member, viewer]:
            with self.subTest(role=user.email):
                self.client.force_authenticate(user=user)
                list_response = self.client.get(self.project_tasks_url)
                detail_response = self.client.get(task_detail_url)
                self.assertEqual(list_response.status_code, status.HTTP_200_OK)
                self.assertEqual(len(list_response.data), 1)
                self.assertEqual(detail_response.status_code, status.HTTP_200_OK)

        for user in [admin, member]:
            with self.subTest(write_role=user.email):
                self.client.force_authenticate(user=user)
                response = self.client.post(
                    self.project_tasks_url,
                    {"title": f"Created by {user.name}"},
                    format="json",
                )
                self.assertEqual(response.status_code, status.HTTP_201_CREATED)
                update_response = self.client.patch(
                    task_detail_url,
                    {"title": f"Updated by {user.name}"},
                    format="json",
                )
                self.assertEqual(update_response.status_code, status.HTTP_200_OK)

        self.client.force_authenticate(user=viewer)
        self.assertEqual(
            self.client.post(
                self.project_tasks_url,
                {"title": "Viewer task"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.patch(
                task_detail_url,
                {"title": "Viewer edit"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.client.force_authenticate(user=self.user2)
        self.assertEqual(
            self.client.get(self.project_tasks_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.get(task_detail_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_retrieve_update_delete_task(self):
        task = Task.objects.create(
            project=self.project,
            title="Setup CI/CD",
            description="GitHub Actions workflow",
            status="TODO",
            priority="MEDIUM",
        )
        task_detail_url = reverse("task-detail", kwargs={"pk": task.id})

        self.client.force_authenticate(user=self.user1)

        # Retrieve (GET -> 200)
        get_res = self.client.get(task_detail_url)
        self.assertEqual(get_res.status_code, status.HTTP_200_OK)
        self.assertEqual(get_res.data["title"], "Setup CI/CD")

        # Update (PATCH -> 200)
        patch_res = self.client.patch(
            task_detail_url,
            {
                "status": "IN_PROGRESS",
                "priority": "URGENT",
                "title": "Setup CI/CD Pipeline",
            },
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        task.refresh_from_db()
        self.assertEqual(task.status, "IN_PROGRESS")
        self.assertEqual(task.priority, "URGENT")
        self.assertEqual(task.title, "Setup CI/CD Pipeline")

        # Delete (DELETE -> 204)
        del_res = self.client.delete(task_detail_url)
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Task.objects.filter(id=task.id).exists())

    def test_task_assignee_restricted_to_workspace_members(self):
        self.client.force_authenticate(user=self.user1)
        member_user = User.objects.create_user(
            email="assigned_member@projectos.io",
            name="Assigned Member",
            password="Password123!",
        )
        outsider_user = User.objects.create_user(
            email="outsider@projectos.io",
            name="Outsider",
            password="Password123!",
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=member_user,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )

        # Assigning workspace member succeeds
        valid_res = self.client.post(
            self.project_tasks_url,
            {"title": "Valid Assignee Task", "assignee": str(member_user.id)},
            format="json",
        )
        self.assertEqual(valid_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(str(valid_res.data["assignee"]), str(member_user.id))

        # Assigning outsider fails
        invalid_res = self.client.post(
            self.project_tasks_url,
            {"title": "Invalid Assignee Task", "assignee": str(outsider_user.id)},
            format="json",
        )
        self.assertEqual(invalid_res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_task_assignee_role_restrictions_and_legacy_viewer_retention(self):
        self.client.force_authenticate(user=self.user1)

        admin_user = User.objects.create_user(
            email="task_admin@projectos.io",
            name="Task Admin",
            password="Password123!",
        )
        member_user = User.objects.create_user(
            email="task_member@projectos.io",
            name="Task Member",
            password="Password123!",
        )
        viewer_user = User.objects.create_user(
            email="task_viewer@projectos.io",
            name="Task Viewer",
            password="Password123!",
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=admin_user,
            role=WorkspaceMembership.RoleChoices.ADMIN,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=member_user,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=viewer_user,
            role=WorkspaceMembership.RoleChoices.VIEWER,
        )

        # 1. Workspace owner assignee succeeds
        res_owner = self.client.post(
            self.project_tasks_url,
            {"title": "Owner Assigned", "assignee": str(self.user1.id)},
            format="json",
        )
        self.assertEqual(res_owner.status_code, status.HTTP_201_CREATED)

        # 2. Admin assignee succeeds
        res_admin = self.client.post(
            self.project_tasks_url,
            {"title": "Admin Assigned", "assignee": str(admin_user.id)},
            format="json",
        )
        self.assertEqual(res_admin.status_code, status.HTTP_201_CREATED)

        # 3. Member assignee succeeds
        res_member = self.client.post(
            self.project_tasks_url,
            {"title": "Member Assigned", "assignee": str(member_user.id)},
            format="json",
        )
        self.assertEqual(res_member.status_code, status.HTTP_201_CREATED)

        # 4. Viewer assignee fails on create
        res_viewer = self.client.post(
            self.project_tasks_url,
            {"title": "Viewer Assigned", "assignee": str(viewer_user.id)},
            format="json",
        )
        self.assertEqual(res_viewer.status_code, status.HTTP_400_BAD_REQUEST)

        # 5. Reassigning existing task to viewer fails
        task = Task.objects.create(
            project=self.project,
            title="Existing Task",
            assignee=member_user,
        )
        task_url = reverse("task-detail", kwargs={"pk": task.id})
        res_reassign_viewer = self.client.patch(
            task_url,
            {"assignee": str(viewer_user.id)},
            format="json",
        )
        self.assertEqual(res_reassign_viewer.status_code, status.HTTP_400_BAD_REQUEST)

        # 6. Editing old task that already has viewer assignee does NOT fail
        old_task = Task.objects.create(
            project=self.project,
            title="Legacy Viewer Task",
            assignee=viewer_user,
        )
        old_task_url = reverse("task-detail", kwargs={"pk": old_task.id})
        # Edit title without sending assignee
        res_edit_legacy = self.client.patch(
            old_task_url,
            {"title": "Updated Legacy Viewer Task"},
            format="json",
        )
        self.assertEqual(res_edit_legacy.status_code, status.HTTP_200_OK)
        self.assertEqual(res_edit_legacy.data["title"], "Updated Legacy Viewer Task")
        self.assertEqual(str(res_edit_legacy.data["assignee"]), str(viewer_user.id))

        # Edit sending same viewer assignee
        res_edit_same = self.client.patch(
            old_task_url,
            {"title": "Updated Again", "assignee": str(viewer_user.id)},
            format="json",
        )
        self.assertEqual(res_edit_same.status_code, status.HTTP_200_OK)

        # Changing legacy task from viewer to member succeeds
        res_upgrade = self.client.patch(
            old_task_url,
            {"assignee": str(member_user.id)},
            format="json",
        )
        self.assertEqual(res_upgrade.status_code, status.HTTP_200_OK)
        self.assertEqual(str(res_upgrade.data["assignee"]), str(member_user.id))

    def test_unauthenticated_user_cannot_access_tasks(self):
        task = Task.objects.create(
            project=self.project,
            title="Protected Task",
        )
        task_detail_url = reverse("task-detail", kwargs={"pk": task.id})

        # List
        self.assertEqual(
            self.client.get(self.project_tasks_url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        # Create
        self.assertEqual(
            self.client.post(
                self.project_tasks_url, {"title": "Task"}, format="json"
            ).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        # Retrieve
        self.assertEqual(
            self.client.get(task_detail_url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        # Update
        self.assertEqual(
            self.client.patch(
                task_detail_url, {"status": "DONE"}, format="json"
            ).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        # Delete
        self.assertEqual(
            self.client.delete(task_detail_url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_unauthorized_user_cannot_access_another_users_tasks(self):
        task = Task.objects.create(
            project=self.project,
            title="Private Task",
        )
        task_detail_url = reverse("task-detail", kwargs={"pk": task.id})

        # User 2 tries to access User 1's project tasks
        self.client.force_authenticate(user=self.user2)

        # List tasks on unauthorized project -> 404
        self.assertEqual(
            self.client.get(self.project_tasks_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        # Create task in unauthorized project -> 404
        self.assertEqual(
            self.client.post(
                self.project_tasks_url, {"title": "Injected Task"}, format="json"
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        # Retrieve unauthorized task -> 404
        self.assertEqual(
            self.client.get(task_detail_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        # Update unauthorized task -> 404
        self.assertEqual(
            self.client.patch(
                task_detail_url, {"status": "DONE"}, format="json"
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        # Delete unauthorized task -> 404
        self.assertEqual(
            self.client.delete(task_detail_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_invalid_task_inputs_return_400(self):
        self.client.force_authenticate(user=self.user1)

        # Empty title
        empty_title_res = self.client.post(
            self.project_tasks_url,
            {"title": "   "},
            format="json",
        )
        self.assertEqual(empty_title_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid status
        invalid_status_res = self.client.post(
            self.project_tasks_url,
            {"title": "Valid Title", "status": "INVALID_STATUS"},
            format="json",
        )
        self.assertEqual(invalid_status_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid priority
        invalid_prio_res = self.client.post(
            self.project_tasks_url,
            {"title": "Valid Title", "priority": "SUPER_HIGH"},
            format="json",
        )
        self.assertEqual(invalid_prio_res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_all_status_choices_valid(self):
        self.client.force_authenticate(user=self.user1)
        valid_statuses = ["TODO", "IN_PROGRESS", "REVIEW", "DONE"]

        for st in valid_statuses:
            res = self.client.post(
                self.project_tasks_url,
                {"title": f"Task for {st}", "status": st},
                format="json",
            )
            self.assertEqual(res.status_code, status.HTTP_201_CREATED)
            self.assertEqual(res.data["status"], st)


class TeamAndRBACAPITests(APITestCase):

    def setUp(self):
        self.owner = User.objects.create_user(
            email="owner@projectos.io",
            name="Owner User",
            password="Password123!",
        )
        self.admin = User.objects.create_user(
            email="admin@projectos.io",
            name="Admin User",
            password="Password123!",
        )
        self.member = User.objects.create_user(
            email="member@projectos.io",
            name="Member User",
            password="Password123!",
        )
        self.viewer = User.objects.create_user(
            email="viewer@projectos.io",
            name="Viewer User",
            password="Password123!",
        )
        self.outsider = User.objects.create_user(
            email="outsider@projectos.io",
            name="Outsider User",
            password="Password123!",
        )

        self.workspace = Workspace.objects.create(name="Engineering Team", owner=self.owner)
        self.owner_membership = WorkspaceMembership.objects.get(
            workspace=self.workspace,
            user=self.owner,
        )

        self.admin_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.admin,
            role=WorkspaceMembership.RoleChoices.ADMIN,
        )
        self.member_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.member,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        self.viewer_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.viewer,
            role=WorkspaceMembership.RoleChoices.VIEWER,
        )

        self.members_url = reverse(
            "workspace-members", kwargs={"workspace_id": self.workspace.id}
        )
        self.invitations_url = reverse(
            "workspace-invitations", kwargs={"workspace_id": self.workspace.id}
        )

    # 1. Membership Isolation & Authentication
    def test_unauthenticated_user_cannot_access_members_or_invitations(self):
        # Members list -> 401
        self.assertEqual(
            self.client.get(self.members_url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        # Create invitation -> 401
        self.assertEqual(
            self.client.post(
                self.invitations_url, {"email": "test@example.com"}, format="json"
            ).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        # Member detail / patch / delete -> 401
        member_url = reverse("member-detail", kwargs={"pk": self.member_membership.id})
        self.assertEqual(
            self.client.patch(member_url, {"role": "ADMIN"}, format="json").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self.client.delete(member_url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_non_member_cannot_access_workspace_members_returns_404(self):
        self.client.force_authenticate(user=self.outsider)

        # Non-member listing members -> 404
        self.assertEqual(
            self.client.get(self.members_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        # Non-member inviting -> 404
        self.assertEqual(
            self.client.post(
                self.invitations_url, {"email": "test@example.com"}, format="json"
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        # Non-member updating or deleting member -> 404
        member_url = reverse("member-detail", kwargs={"pk": self.member_membership.id})
        self.assertEqual(
            self.client.patch(member_url, {"role": "ADMIN"}, format="json").status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.delete(member_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_all_workspace_members_can_list_members(self):
        for user in [self.owner, self.admin, self.member, self.viewer]:
            self.client.force_authenticate(user=user)
            res = self.client.get(self.members_url)
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            self.assertEqual(len(res.data), 4)

    # 2. Permissions on Invitations
    def test_only_owner_and_admin_can_invite(self):
        # Member -> 403
        self.client.force_authenticate(user=self.member)
        res_member = self.client.post(
            self.invitations_url,
            {"email": "invited_by_member@projectos.io", "role": "MEMBER"},
            format="json",
        )
        self.assertEqual(res_member.status_code, status.HTTP_403_FORBIDDEN)

        # Viewer -> 403
        self.client.force_authenticate(user=self.viewer)
        res_viewer = self.client.post(
            self.invitations_url,
            {"email": "invited_by_viewer@projectos.io", "role": "MEMBER"},
            format="json",
        )
        self.assertEqual(res_viewer.status_code, status.HTTP_403_FORBIDDEN)

        # Admin -> 201 (can invite viewer or member)
        self.client.force_authenticate(user=self.admin)
        res_admin = self.client.post(
            self.invitations_url,
            {"email": "invited_by_admin@projectos.io", "role": "VIEWER"},
            format="json",
        )
        self.assertEqual(res_admin.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_admin.data["email"], "invited_by_admin@projectos.io")
        self.assertEqual(res_admin.data["role"], "VIEWER")

        res_admin_member = self.client.post(
            self.invitations_url,
            {"email": "invited_member_by_admin@projectos.io", "role": "MEMBER"},
            format="json",
        )
        self.assertEqual(res_admin_member.status_code, status.HTTP_201_CREATED)

        # Admin cannot invite as ADMIN -> 403
        res_admin_as_admin = self.client.post(
            self.invitations_url,
            {"email": "invited_as_admin_by_admin@projectos.io", "role": "ADMIN"},
            format="json",
        )
        self.assertEqual(res_admin_as_admin.status_code, status.HTTP_403_FORBIDDEN)

        # Owner -> 201 (can invite as ADMIN)
        self.client.force_authenticate(user=self.owner)
        res_owner = self.client.post(
            self.invitations_url,
            {"email": "invited_by_owner@projectos.io", "role": "ADMIN"},
            format="json",
        )
        self.assertEqual(res_owner.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_owner.data["email"], "invited_by_owner@projectos.io")

    def test_invalid_invitation_input_returns_400(self):
        self.client.force_authenticate(user=self.owner)

        # Empty email
        res_empty = self.client.post(
            self.invitations_url,
            {"email": "", "role": "MEMBER"},
            format="json",
        )
        self.assertEqual(res_empty.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid email
        res_bad_email = self.client.post(
            self.invitations_url,
            {"email": "not-an-email", "role": "MEMBER"},
            format="json",
        )
        self.assertEqual(res_bad_email.status_code, status.HTTP_400_BAD_REQUEST)

        # Cannot invite as OWNER
        res_owner_role = self.client.post(
            self.invitations_url,
            {"email": "coowner@projectos.io", "role": "OWNER"},
            format="json",
        )
        self.assertEqual(res_owner_role.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid role string
        res_bad_role = self.client.post(
            self.invitations_url,
            {"email": "someone@projectos.io", "role": "SUPERADMIN"},
            format="json",
        )
        self.assertEqual(res_bad_role.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_invite_already_existing_member_returns_400(self):
        self.client.force_authenticate(user=self.owner)
        res = self.client.post(
            self.invitations_url,
            {"email": self.member.email, "role": "MEMBER"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_pending_invitation_prevented_returns_400(self):
        self.client.force_authenticate(user=self.owner)
        # First invite -> 201
        res1 = self.client.post(
            self.invitations_url,
            {"email": "candidate@projectos.io", "role": "MEMBER"},
            format="json",
        )
        self.assertEqual(res1.status_code, status.HTTP_201_CREATED)

        # Second invite -> 400
        res2 = self.client.post(
            self.invitations_url,
            {"email": "candidate@projectos.io", "role": "MEMBER"},
            format="json",
        )
        self.assertEqual(res2.status_code, status.HTTP_400_BAD_REQUEST)

    # 3. Acceptance, Rejection & Expiration
    def test_invited_user_can_accept_invitation(self):
        self.client.force_authenticate(user=self.owner)
        invite_res = self.client.post(
            self.invitations_url,
            {"email": self.outsider.email, "role": "ADMIN"},
            format="json",
        )
        invitation_id = invite_res.data["id"]

        # Outsider accepts
        self.client.force_authenticate(user=self.outsider)
        accept_url = reverse("invitation-accept", kwargs={"pk": invitation_id})
        res_accept = self.client.post(accept_url, format="json")
        self.assertEqual(res_accept.status_code, status.HTTP_200_OK)

        # Check membership created
        membership = WorkspaceMembership.objects.filter(
            workspace=self.workspace,
            user=self.outsider,
        ).first()
        self.assertIsNotNone(membership)
        self.assertEqual(membership.role, WorkspaceMembership.RoleChoices.ADMIN)

        # Check invitation status updated
        invitation = WorkspaceInvitation.objects.get(id=invitation_id)
        self.assertEqual(invitation.status, WorkspaceInvitation.StatusChoices.ACCEPTED)

    def test_wrong_user_cannot_accept_another_users_invitation_returns_403(self):
        self.client.force_authenticate(user=self.owner)
        invite_res = self.client.post(
            self.invitations_url,
            {"email": self.outsider.email, "role": "MEMBER"},
            format="json",
        )
        invitation_id = invite_res.data["id"]

        # Self.member tries to accept outsider's invitation -> 403
        self.client.force_authenticate(user=self.member)
        accept_url = reverse("invitation-accept", kwargs={"pk": invitation_id})
        res = self.client.post(accept_url, format="json")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_cannot_accept_expired_invitation_returns_400(self):
        past_time = timezone.now() - datetime.timedelta(days=1)
        invitation = WorkspaceInvitation.objects.create(
            workspace=self.workspace,
            email=self.outsider.email,
            role=WorkspaceMembership.RoleChoices.MEMBER,
            invited_by=self.owner,
            expires_at=past_time,
            status=WorkspaceInvitation.StatusChoices.PENDING,
        )

        self.client.force_authenticate(user=self.outsider)
        accept_url = reverse("invitation-accept", kwargs={"pk": invitation.id})
        res = self.client.post(accept_url, format="json")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        invitation.refresh_from_db()
        self.assertEqual(invitation.status, WorkspaceInvitation.StatusChoices.EXPIRED)

    def test_invited_user_can_reject_invitation(self):
        self.client.force_authenticate(user=self.owner)
        invite_res = self.client.post(
            self.invitations_url,
            {"email": self.outsider.email, "role": "MEMBER"},
            format="json",
        )
        invitation_id = invite_res.data["id"]

        self.client.force_authenticate(user=self.outsider)
        reject_url = reverse("invitation-reject", kwargs={"pk": invitation_id})
        res = self.client.post(reject_url, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        invitation = WorkspaceInvitation.objects.get(id=invitation_id)
        self.assertEqual(invitation.status, WorkspaceInvitation.StatusChoices.REJECTED)
        self.assertFalse(
            WorkspaceMembership.objects.filter(
                workspace=self.workspace, user=self.outsider
            ).exists()
        )

    # 4. Role Changes
    def test_owner_can_change_member_role(self):
        self.client.force_authenticate(user=self.owner)
        member_url = reverse("member-detail", kwargs={"pk": self.member_membership.id})
        res = self.client.patch(member_url, {"role": "ADMIN"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.member_membership.refresh_from_db()
        self.assertEqual(self.member_membership.role, WorkspaceMembership.RoleChoices.ADMIN)

    def test_admin_can_change_member_and_viewer_roles(self):
        self.client.force_authenticate(user=self.admin)
        viewer_url = reverse("member-detail", kwargs={"pk": self.viewer_membership.id})
        res = self.client.patch(viewer_url, {"role": "MEMBER"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.viewer_membership.refresh_from_db()
        self.assertEqual(self.viewer_membership.role, WorkspaceMembership.RoleChoices.MEMBER)

    def test_member_and_viewer_cannot_change_roles_returns_403(self):
        viewer_url = reverse("member-detail", kwargs={"pk": self.viewer_membership.id})

        # Member tries -> 403
        self.client.force_authenticate(user=self.member)
        self.assertEqual(
            self.client.patch(viewer_url, {"role": "ADMIN"}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Viewer tries -> 403
        self.client.force_authenticate(user=self.viewer)
        self.assertEqual(
            self.client.patch(viewer_url, {"role": "ADMIN"}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_admin_cannot_change_another_admin_or_owner_role(self):
        self.client.force_authenticate(user=self.admin)

        # Admin tries to change another admin -> 403
        another_admin_user = User.objects.create_user(
            email="admin2@projectos.io",
            name="Admin Two",
            password="Password123!",
        )
        another_admin_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=another_admin_user,
            role=WorkspaceMembership.RoleChoices.ADMIN,
        )
        url = reverse("member-detail", kwargs={"pk": another_admin_membership.id})
        res_admin = self.client.patch(url, {"role": "MEMBER"}, format="json")
        self.assertEqual(res_admin.status_code, status.HTTP_403_FORBIDDEN)

        # Admin tries to change owner -> 400 (owner protected)
        owner_url = reverse("member-detail", kwargs={"pk": self.owner_membership.id})
        res_owner = self.client.patch(owner_url, {"role": "ADMIN"}, format="json")
        self.assertEqual(res_owner.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_cannot_grant_admin_role_returns_403(self):
        self.client.force_authenticate(user=self.admin)
        member_url = reverse("member-detail", kwargs={"pk": self.member_membership.id})
        res = self.client.patch(member_url, {"role": "ADMIN"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_can_change_member_role_to_viewer_and_back(self):
        self.client.force_authenticate(user=self.admin)
        member_url = reverse("member-detail", kwargs={"pk": self.member_membership.id})
        res = self.client.patch(member_url, {"role": "VIEWER"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["role"], "VIEWER")

        res_back = self.client.patch(member_url, {"role": "MEMBER"}, format="json")
        self.assertEqual(res_back.status_code, status.HTTP_200_OK)
        self.assertEqual(res_back.data["role"], "MEMBER")

    def test_owner_can_grant_admin_role(self):
        self.client.force_authenticate(user=self.owner)
        member_url = reverse("member-detail", kwargs={"pk": self.member_membership.id})
        res = self.client.patch(member_url, {"role": "ADMIN"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["role"], "ADMIN")

    def test_cannot_change_role_to_owner_returns_400(self):
        self.client.force_authenticate(user=self.owner)
        member_url = reverse("member-detail", kwargs={"pk": self.member_membership.id})
        res = self.client.patch(member_url, {"role": "OWNER"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    # 5. Owner Protection & Member Removal
    def test_owner_cannot_be_removed_returns_400(self):
        owner_url = reverse("member-detail", kwargs={"pk": self.owner_membership.id})

        # Owner tries to remove themselves -> 400
        self.client.force_authenticate(user=self.owner)
        res_owner = self.client.delete(owner_url)
        self.assertEqual(res_owner.status_code, status.HTTP_400_BAD_REQUEST)

        # Admin tries to remove owner -> 400
        self.client.force_authenticate(user=self.admin)
        res_admin = self.client.delete(owner_url)
        self.assertEqual(res_admin.status_code, status.HTTP_400_BAD_REQUEST)

        # Verify owner still exists
        self.assertTrue(
            WorkspaceMembership.objects.filter(id=self.owner_membership.id).exists()
        )

    def test_owner_role_cannot_be_modified_returns_400(self):
        self.client.force_authenticate(user=self.owner)
        owner_url = reverse("member-detail", kwargs={"pk": self.owner_membership.id})
        res = self.client.patch(owner_url, {"role": "ADMIN"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_owner_can_remove_member(self):
        self.client.force_authenticate(user=self.owner)
        member_url = reverse("member-detail", kwargs={"pk": self.member_membership.id})
        res = self.client.delete(member_url)
        self.assertEqual(res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(
            WorkspaceMembership.objects.filter(id=self.member_membership.id).exists()
        )

    def test_admin_can_remove_member_and_viewer(self):
        self.client.force_authenticate(user=self.admin)
        viewer_url = reverse("member-detail", kwargs={"pk": self.viewer_membership.id})
        res = self.client.delete(viewer_url)
        self.assertEqual(res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(
            WorkspaceMembership.objects.filter(id=self.viewer_membership.id).exists()
        )

    def test_admin_cannot_remove_another_admin_returns_403(self):
        another_admin_user = User.objects.create_user(
            email="admin3@projectos.io",
            name="Admin Three",
            password="Password123!",
        )
        another_admin_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=another_admin_user,
            role=WorkspaceMembership.RoleChoices.ADMIN,
        )
        self.client.force_authenticate(user=self.admin)
        url = reverse("member-detail", kwargs={"pk": another_admin_membership.id})
        res = self.client.delete(url)
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_member_and_viewer_cannot_remove_members_returns_403(self):
        viewer_url = reverse("member-detail", kwargs={"pk": self.viewer_membership.id})

        # Member tries -> 403
        self.client.force_authenticate(user=self.member)
        self.assertEqual(
            self.client.delete(viewer_url).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Viewer tries -> 403
        self.client.force_authenticate(user=self.viewer)
        self.assertEqual(
            self.client.delete(viewer_url).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_unique_membership_constraint_prevents_duplicate_membership(self):
        with self.assertRaises(IntegrityError):
            WorkspaceMembership.objects.create(
                workspace=self.workspace,
                user=self.member,
                role=WorkspaceMembership.RoleChoices.VIEWER,
            )


class ProjectDocumentAPITests(APITestCase):

    def setUp(self):
        self.owner = User.objects.create_user(
            email="doc_owner@projectos.io",
            name="Doc Owner",
            password="Password123!",
        )
        self.member = User.objects.create_user(
            email="doc_member@projectos.io",
            name="Doc Member",
            password="Password123!",
        )
        self.viewer = User.objects.create_user(
            email="doc_viewer@projectos.io",
            name="Doc Viewer",
            password="Password123!",
        )
        self.outsider = User.objects.create_user(
            email="doc_outsider@projectos.io",
            name="Doc Outsider",
            password="Password123!",
        )

        self.workspace = Workspace.objects.create(
            name="Docs Workspace",
            owner=self.owner,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.member,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.viewer,
            role=WorkspaceMembership.RoleChoices.VIEWER,
        )

        self.project = Project.objects.create(
            workspace=self.workspace,
            name="Platform Docs Project",
            description="Documentation for Core Platform",
        )

        self.docs_url = reverse(
            "project-documents", kwargs={"project_id": self.project.id}
        )

    def test_unauthenticated_cannot_access_documents(self):
        # List
        self.assertEqual(
            self.client.get(self.docs_url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        # Create
        self.assertEqual(
            self.client.post(
                self.docs_url,
                {"title": "Unauth Doc", "content": "Some text"},
                format="json",
            ).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        doc = Document.objects.create(
            project=self.project,
            title="Existing Doc",
            content="Markdown",
            created_by=self.owner,
        )
        detail_url = reverse("document-detail", kwargs={"pk": doc.id})

        # Retrieve
        self.assertEqual(
            self.client.get(detail_url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        # Update
        self.assertEqual(
            self.client.patch(
                detail_url, {"title": "New Title"}, format="json"
            ).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        # Delete
        self.assertEqual(
            self.client.delete(detail_url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_outsider_cannot_access_project_documents_returns_404(self):
        self.client.force_authenticate(user=self.outsider)

        # List
        self.assertEqual(
            self.client.get(self.docs_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        # Create
        self.assertEqual(
            self.client.post(
                self.docs_url,
                {"title": "Injected Doc", "content": "Injected content"},
                format="json",
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )

        doc = Document.objects.create(
            project=self.project,
            title="Secret Doc",
            content="Confidential",
            created_by=self.owner,
        )
        detail_url = reverse("document-detail", kwargs={"pk": doc.id})

        # Retrieve
        self.assertEqual(
            self.client.get(detail_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        # Update
        self.assertEqual(
            self.client.patch(
                detail_url, {"title": "Hacked Title"}, format="json"
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        # Delete
        self.assertEqual(
            self.client.delete(detail_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_owner_and_member_can_create_and_list_documents(self):
        # Owner creates doc
        self.client.force_authenticate(user=self.owner)
        owner_res = self.client.post(
            self.docs_url,
            {
                "title": "Architecture RFC",
                "content": "# Architecture\n\nMicroservices overview.",
            },
            format="json",
        )
        self.assertEqual(owner_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(owner_res.data["title"], "Architecture RFC")
        self.assertEqual(
            owner_res.data["content"], "# Architecture\n\nMicroservices overview."
        )
        self.assertEqual(str(owner_res.data["project"]), str(self.project.id))
        self.assertEqual(str(owner_res.data["created_by"]), str(self.owner.id))

        # Member creates doc
        self.client.force_authenticate(user=self.member)
        member_res = self.client.post(
            self.docs_url,
            {
                "title": "API Specification",
                "content": "## Endpoints\n- GET /api/v1/health",
            },
            format="json",
        )
        self.assertEqual(member_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(member_res.data["title"], "API Specification")
        self.assertEqual(str(member_res.data["created_by"]), str(self.member.id))

        # List documents (GET -> 200)
        list_res = self.client.get(self.docs_url)
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_res.data), 2)

    def test_viewer_can_list_and_retrieve_but_cannot_create_update_delete(self):
        doc = Document.objects.create(
            project=self.project,
            title="Read Only Guide",
            content="# Welcome\nRead-only text.",
            created_by=self.owner,
        )
        detail_url = reverse("document-detail", kwargs={"pk": doc.id})

        self.client.force_authenticate(user=self.viewer)

        # Viewer can list (GET -> 200)
        list_res = self.client.get(self.docs_url)
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_res.data), 1)

        # Viewer can retrieve (GET -> 200)
        get_res = self.client.get(detail_url)
        self.assertEqual(get_res.status_code, status.HTTP_200_OK)
        self.assertEqual(get_res.data["title"], "Read Only Guide")

        # Viewer cannot create (POST -> 403)
        post_res = self.client.post(
            self.docs_url,
            {"title": "Viewer Note", "content": "Forbidden"},
            format="json",
        )
        self.assertEqual(post_res.status_code, status.HTTP_403_FORBIDDEN)

        # Viewer cannot update (PATCH -> 403)
        patch_res = self.client.patch(
            detail_url,
            {"title": "Viewer Edit"},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_403_FORBIDDEN)

        # Viewer cannot delete (DELETE -> 403)
        del_res = self.client.delete(detail_url)
        self.assertEqual(del_res.status_code, status.HTTP_403_FORBIDDEN)

    def test_retrieve_update_delete_document(self):
        doc = Document.objects.create(
            project=self.project,
            title="Initial Title",
            content="Initial Content",
            created_by=self.owner,
        )
        detail_url = reverse("document-detail", kwargs={"pk": doc.id})

        self.client.force_authenticate(user=self.owner)

        # Retrieve (GET -> 200)
        get_res = self.client.get(detail_url)
        self.assertEqual(get_res.status_code, status.HTTP_200_OK)
        self.assertEqual(get_res.data["title"], "Initial Title")

        # Update (PATCH -> 200)
        patch_res = self.client.patch(
            detail_url,
            {"title": "Updated RFC", "content": "Updated content with **markdown**."},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        doc.refresh_from_db()
        self.assertEqual(doc.title, "Updated RFC")
        self.assertEqual(doc.content, "Updated content with **markdown**.")

        # Delete (DELETE -> 204)
        del_res = self.client.delete(detail_url)
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Document.objects.filter(id=doc.id).exists())

    def test_invalid_document_input_returns_400(self):
        self.client.force_authenticate(user=self.owner)

        # Empty title -> 400
        res_empty = self.client.post(
            self.docs_url,
            {"title": "   ", "content": "Valid content"},
            format="json",
        )
        self.assertEqual(res_empty.status_code, status.HTTP_400_BAD_REQUEST)

        # Missing title -> 400
        res_missing = self.client.post(
            self.docs_url,
            {"content": "Missing title"},
            format="json",
        )
        self.assertEqual(res_missing.status_code, status.HTTP_400_BAD_REQUEST)

        # Create valid doc for testing patch
        doc = Document.objects.create(
            project=self.project,
            title="Valid Document",
            content="Some markdown",
            created_by=self.owner,
        )
        detail_url = reverse("document-detail", kwargs={"pk": doc.id})

        # Patch with empty title -> 400
        patch_empty = self.client.patch(
            detail_url,
            {"title": "   "},
            format="json",
        )
        self.assertEqual(patch_empty.status_code, status.HTTP_400_BAD_REQUEST)

    def test_nonexistent_project_or_document_returns_404(self):
        self.client.force_authenticate(user=self.owner)

        # Nonexistent project
        non_existent_project_url = reverse(
            "project-documents", kwargs={"project_id": uuid.uuid4()}
        )
        self.assertEqual(
            self.client.get(non_existent_project_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )

        # Nonexistent document
        non_existent_doc_url = reverse(
            "document-detail", kwargs={"pk": uuid.uuid4()}
        )
        self.assertEqual(
            self.client.get(non_existent_doc_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )
