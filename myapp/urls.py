from django.urls import path
from . import views

urlpatterns = [
    path('', views.home, name='home'),
    path('users/', views.user_list, name='user_list'),
    path('users/create/', views.user_create, name='user_create'),
    path('users/<int:user_id>/', views.user_detail, name='user_detail'),
    path('users/<int:user_id>/update/', views.user_update, name='user_update'),
    path('users/<int:user_id>/delete/', views.user_delete, name='user_delete'),
    path('users/<int:user_id>/mark-expired/', views.mark_user_expired, name='mark_user_expired'),
    path('users/<int:user_id>/revert-alive/', views.revert_user_alive, name='revert_user_alive'),
    path('upload/', views.csv_upload, name='csv_upload'),
    path('upload-status/<int:upload_id>/', views.upload_status, name='upload_status'),
    path('upload-progress/<int:upload_id>/', views.upload_progress_api, name='upload_progress_api'),
    path('download-template/', views.download_template, name='download_template'),
    path('download-report/<int:upload_id>/', views.download_report, name='download_report'),
    path('download-original-csv/<int:upload_id>/', views.download_original_csv, name='download_original_csv'),
]