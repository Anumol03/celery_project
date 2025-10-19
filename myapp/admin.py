from django.contrib import admin
from django.utils.html import format_html
from django.urls import path
from django.shortcuts import render, redirect
from django.contrib import messages
import csv
from .models import User, CSVUpload
from .tasks import process_csv_upload_task


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ('name', 'email', 'wallet_balance', 'is_expired', 'expired_date', 'created_at')
    list_filter = ('is_expired', 'created_at')
    search_fields = ('name', 'email')
    readonly_fields = ('created_at', 'updated_at')
    actions = ['mark_as_expired', 'revert_to_alive']

    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'email', 'wallet_balance')
        }),
        ('Status Information', {
            'fields': ('is_expired', 'expired_date')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def mark_as_expired(self, request, queryset):
        for user in queryset:
            success, message = user.mark_expired()
            if success:
                messages.success(request, f"User {user.name} marked as expired")
            else:
                messages.error(request, f"Failed to mark {user.name} as expired: {message}")

    mark_as_expired.short_description = "Mark selected users as expired"

    def revert_to_alive(self, request, queryset):
        for user in queryset:
            success, message = user.revert_to_alive()
            if success:
                messages.success(request, f"User {user.name} reverted to alive")
            else:
                messages.error(request, f"Failed to revert {user.name}: {message}")

    revert_to_alive.short_description = "Revert selected users to alive"


@admin.register(CSVUpload)
class CSVUploadAdmin(admin.ModelAdmin):
    list_display = (
    'id', 'file_name', 'original_filename', 'status', 'total_rows', 'successful_rows', 'failed_rows', 'created_at',
    'download_links')
    list_filter = ('status', 'created_at')
    readonly_fields = (
    'status', 'total_rows', 'successful_rows', 'failed_rows', 'error_report', 'created_at', 'completed_at',
    'original_filename')
    actions = ['reprocess_csv']

    def file_name(self, obj):
        return obj.file.name.split('/')[-1]

    file_name.short_description = 'File Name'

    def download_links(self, obj):
        links = []
        if obj.file:
            links.append(
                f'<a href="/download-original-csv/{obj.id}/" class="btn btn-sm btn-info" title="Download Original CSV">📥 Original</a>')
        if obj.error_report:
            links.append(
                f'<a href="/download-report/{obj.id}/" class="btn btn-sm btn-warning" title="Download Error Report">📊 Errors</a>')
        return format_html(' '.join(links)) if links else '-'

    download_links.short_description = 'Downloads'

    def reprocess_csv(self, request, queryset):
        for csv_upload in queryset:
            if csv_upload.status in ['failed', 'partial']:
                process_csv_upload_task.delay(csv_upload.id)
                messages.info(request, f"Reprocessing CSV upload {csv_upload.id}")

    reprocess_csv.short_description = "Reprocess selected CSV uploads"