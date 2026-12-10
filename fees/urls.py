from django.urls import path

from fees import views

app_name = "fees"

urlpatterns = [
    path("heads/", views.head_list, name="head-list"),
    path("heads/add/", views.head_create, name="head-create"),
    path("heads/<int:pk>/edit/", views.head_update, name="head-update"),
    path("heads/<int:pk>/archive/", views.head_archive, name="head-archive"),
    path("heads/<int:pk>/restore/", views.head_restore, name="head-restore"),
    path("structures/", views.structure_list, name="structure-list"),
    path("structures/add/", views.structure_create, name="structure-create"),
    path("structures/<int:pk>/", views.structure_detail, name="structure-detail"),
    path("structures/<int:pk>/charges/add/", views.line_add, name="line-add"),
    path("charges/<int:pk>/remove/", views.line_remove, name="line-remove"),
    path("structures/<int:pk>/activate/", views.structure_activate, name="structure-activate"),
    path("structures/<int:pk>/retire/", views.structure_retire, name="structure-retire"),
]
