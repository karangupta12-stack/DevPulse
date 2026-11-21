from django.contrib import admin
from .models import Workspace, WorkspaceMembership, WorkspaceInvitation, Project, Task, Document

admin.site.register(Workspace)
admin.site.register(WorkspaceMembership)
admin.site.register(WorkspaceInvitation)
admin.site.register(Project)
admin.site.register(Task)
admin.site.register(Document)
