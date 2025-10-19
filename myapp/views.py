import csv
import json
import os
from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse, JsonResponse
from django.contrib import messages
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.db import IntegrityError, DataError
from django.core.cache import cache
from django.db.models import Sum
from decimal import Decimal, InvalidOperation
from .models import User, CSVUpload, Notification
from .tasks import process_csv_upload_task, get_upload_progress, update_upload_progress


def get_notifications_context():
    """Get notifications for the navbar"""
    recent_notifications = Notification.objects.all().order_by('-timestamp')[:5]
    unread_count = Notification.objects.filter(read=False).count()
    return {
        'recent_notifications': recent_notifications,
        'unread_notifications_count': unread_count
    }


def home(request):
    """Home page with dashboard"""
    try:
        total_users = User.objects.count()
        active_users = User.objects.filter(is_expired=False).count()
        expired_users = User.objects.filter(is_expired=True).count()
        recent_uploads = CSVUpload.objects.all().order_by('-created_at')[:5]

        # Wallet balance summary
        total_wallet_balance = User.objects.aggregate(total=Sum('wallet_balance'))['total'] or 0
        active_users_balance = User.objects.filter(is_expired=False).aggregate(total=Sum('wallet_balance'))[
                                   'total'] or 0
        expired_users_balance = User.objects.filter(is_expired=True).aggregate(total=Sum('wallet_balance'))[
                                    'total'] or 0

        context = {
            'total_users': total_users,
            'active_users': active_users,
            'expired_users': expired_users,
            'recent_uploads': recent_uploads,
            'total_wallet_balance': total_wallet_balance,
            'active_users_balance': active_users_balance,
            'expired_users_balance': expired_users_balance,
        }
        context.update(get_notifications_context())
        return render(request, 'myapp/home.html', context)
    except Exception as e:
        messages.error(request, f'Error loading dashboard: {str(e)}')
        context = get_notifications_context()
        return render(request, 'myapp/home.html', context)


def user_list(request):
    """List all users"""
    try:
        users = User.objects.all().order_by('-created_at')

        # Wallet balance summary
        total_wallet_balance = User.objects.aggregate(total=Sum('wallet_balance'))['total'] or 0
        active_users_balance = User.objects.filter(is_expired=False).aggregate(total=Sum('wallet_balance'))[
                                   'total'] or 0
        expired_users_balance = User.objects.filter(is_expired=True).aggregate(total=Sum('wallet_balance'))[
                                    'total'] or 0

        context = {
            'users': users,
            'total_wallet_balance': total_wallet_balance,
            'active_users_balance': active_users_balance,
            'expired_users_balance': expired_users_balance,
        }
        context.update(get_notifications_context())
        return render(request, 'myapp/user_list.html', context)
    except Exception as e:
        messages.error(request, f'Error loading users: {str(e)}')
        context = get_notifications_context()
        return render(request, 'myapp/user_list.html', {'users': []})


def user_create(request):
    """Create new user"""
    if request.method == 'POST':
        try:
            name = request.POST.get('name', '').strip()
            email = request.POST.get('email', '').strip().lower()
            wallet_balance_str = request.POST.get('wallet_balance', '0').strip()

            if not name or not email:
                messages.error(request, 'Name and email are required.')
                context = get_notifications_context()
                return render(request, 'myapp/user_form.html', {'action': 'Create', **context})

            try:
                wallet_balance = Decimal(wallet_balance_str)
                if wallet_balance < 0:
                    messages.error(request, 'Wallet balance cannot be negative.')
                    context = get_notifications_context()
                    return render(request, 'myapp/user_form.html', {'action': 'Create', **context})
            except (InvalidOperation, ValueError):
                messages.error(request, 'Invalid wallet balance format.')
                context = get_notifications_context()
                return render(request, 'myapp/user_form.html', {'action': 'Create', **context})

            # Check max users limit
            if User.objects.count() >= 10:
                messages.error(request, 'Maximum 10 members limit reached.')
                context = get_notifications_context()
                return render(request, 'myapp/user_form.html', {'action': 'Create', **context})

            user = User.objects.create(
                name=name,
                email=email,
                wallet_balance=wallet_balance
            )

            # Create notification
            Notification.objects.create(
                message=f"New user {user.name} created with wallet balance ₹{wallet_balance}.",
                notification_type='system'
            )

            messages.success(request, f'User {user.name} created successfully!')
            return redirect('user_list')

        except IntegrityError:
            messages.error(request, 'A user with this email already exists.')
        except Exception as e:
            messages.error(request, f'Error creating user: {str(e)}')

    context = get_notifications_context()
    return render(request, 'myapp/user_form.html', {'action': 'Create', **context})


def user_detail(request, user_id):
    """User detail view"""
    try:
        user = get_object_or_404(User, id=user_id)
        context = {'user': user}
        context.update(get_notifications_context())
        return render(request, 'myapp/user_detail.html', context)
    except Exception as e:
        messages.error(request, f'Error loading user: {str(e)}')
        return redirect('user_list')


def user_update(request, user_id):
    """Update user"""
    user = get_object_or_404(User, id=user_id)

    if request.method == 'POST':
        try:
            name = request.POST.get('name', '').strip()
            email = request.POST.get('email', '').strip().lower()
            wallet_balance_str = request.POST.get('wallet_balance', '0').strip()

            if not name or not email:
                messages.error(request, 'Name and email are required.')
                context = get_notifications_context()
                return render(request, 'myapp/user_form.html', {'user': user, 'action': 'Update', **context})

            try:
                wallet_balance = Decimal(wallet_balance_str)
                if wallet_balance < 0:
                    messages.error(request, 'Wallet balance cannot be negative.')
                    context = get_notifications_context()
                    return render(request, 'myapp/user_form.html', {'user': user, 'action': 'Update', **context})
            except (InvalidOperation, ValueError):
                messages.error(request, 'Invalid wallet balance format.')
                context = get_notifications_context()
                return render(request, 'myapp/user_form.html', {'user': user, 'action': 'Update', **context})

            # Check if email is being changed to an existing one
            if email != user.email and User.objects.filter(email=email).exists():
                messages.error(request, 'A user with this email already exists.')
                context = get_notifications_context()
                return render(request, 'myapp/user_form.html', {'user': user, 'action': 'Update', **context})

            old_name = user.name
            user.name = name
            user.email = email
            user.wallet_balance = wallet_balance
            user.save()

            # Create notification
            Notification.objects.create(
                message=f"User {old_name} updated. New name: {user.name}, Wallet: ₹{wallet_balance}",
                notification_type='system'
            )

            messages.success(request, f'User {user.name} updated successfully!')
            return redirect('user_detail', user_id=user.id)

        except Exception as e:
            messages.error(request, f'Error updating user: {str(e)}')

    context = get_notifications_context()
    return render(request, 'myapp/user_form.html', {'user': user, 'action': 'Update', **context})


def user_delete(request, user_id):
    """Delete user"""
    user = get_object_or_404(User, id=user_id)

    if request.method == 'POST':
        try:
            user_name = user.name
            user.delete()

            # Create notification
            Notification.objects.create(
                message=f"User {user_name} deleted from the system.",
                notification_type='system'
            )

            messages.success(request, f'User {user_name} deleted successfully!')
            return redirect('user_list')
        except Exception as e:
            messages.error(request, f'Error deleting user: {str(e)}')
            return redirect('user_detail', user_id=user_id)

    context = get_notifications_context()
    return render(request, 'myapp/user_confirm_delete.html', {'user': user, **context})


def mark_user_expired(request, user_id):
    """Mark user as expired"""
    user = get_object_or_404(User, id=user_id)

    if request.method == 'POST':
        success, message = user.mark_expired()
        if success:
            messages.success(request, message)
        else:
            messages.error(request, message)

    return redirect('user_list')


def revert_user_alive(request, user_id):
    """Revert user to alive"""
    user = get_object_or_404(User, id=user_id)

    if request.method == 'POST':
        success, message = user.revert_to_alive()
        if success:
            messages.success(request, message)
        else:
            messages.error(request, message)

    return redirect('user_list')


def csv_upload(request):
    """CSV upload view"""
    if request.method == 'POST' and request.FILES.get('csv_file'):
        csv_file = request.FILES['csv_file']

        # Validate file type
        if not csv_file.name.endswith('.csv'):
            messages.error(request, 'Please upload a CSV file.')
            return redirect('csv_upload')

        try:
            # Create CSV upload record with original filename
            csv_upload = CSVUpload.objects.create(
                file=csv_file,
                original_filename=csv_file.name
            )

            # Initialize progress in cache
            progress_data = {
                'status': 'pending',
                'current_row': 0,
                'total_rows': 0,
                'successful_count': 0,
                'failed_count': 0,
                'message': 'Upload received, starting processing...'
            }
            update_upload_progress(csv_upload.id, progress_data)

            # Start background processing
            process_csv_upload_task.delay(csv_upload.id)

            # Create notification
            Notification.objects.create(
                message=f"CSV upload started: {csv_file.name}",
                notification_type='csv_upload'
            )

            messages.info(request, 'CSV upload started. You will be notified when processing is complete.')
            return redirect('upload_status', upload_id=csv_upload.id)

        except Exception as e:
            messages.error(request, f'Error starting upload: {str(e)}')
            return redirect('csv_upload')

    context = get_notifications_context()
    return render(request, 'myapp/csv_upload.html', context)


def upload_status(request, upload_id):
    """Check upload status"""
    try:
        upload = get_object_or_404(CSVUpload, id=upload_id)
        context = {'upload': upload}
        context.update(get_notifications_context())
        return render(request, 'myapp/upload_status.html', context)
    except Exception as e:
        messages.error(request, f'Error loading upload status: {str(e)}')
        return redirect('csv_upload')


@csrf_exempt
@require_http_methods(["GET"])
def upload_progress_api(request, upload_id):
    """API endpoint for checking upload progress (for polling)"""
    try:
        # First check cache for real-time progress
        progress_data = get_upload_progress(upload_id)

        if progress_data:
            return JsonResponse(progress_data)

        # Fallback to database if no cache data
        upload = get_object_or_404(CSVUpload, id=upload_id)

        return JsonResponse({
            'id': upload.id,
            'status': upload.status,
            'total_rows': upload.total_rows,
            'successful_count': upload.successful_rows,
            'failed_count': upload.failed_rows,
            'current_row': upload.successful_rows + upload.failed_rows,
            'message': f'Processed {upload.successful_rows + upload.failed_rows} of {upload.total_rows} rows',
            'has_error_report': bool(upload.error_report),
            'completed_at': upload.completed_at.isoformat() if upload.completed_at else None,
        })
    except Exception as e:
        return JsonResponse({'error': str(e), 'status': 'error'}, status=500)


def download_original_csv(request, upload_id):
    """Download the original uploaded CSV file"""
    try:
        upload = get_object_or_404(CSVUpload, id=upload_id)

        if not upload.file:
            messages.error(request, 'Original CSV file not found.')
            return redirect('upload_status', upload_id=upload_id)

        response = HttpResponse(upload.file, content_type='text/csv')
        filename = upload.original_filename or f'original_upload_{upload_id}.csv'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response
    except Exception as e:
        messages.error(request, f'Error downloading original CSV: {str(e)}')
        return redirect('upload_status', upload_id=upload_id)


def download_template(request):
    """Download CSV template"""
    try:
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="user_upload_template.csv"'

        writer = csv.writer(response)
        writer.writerow(['name', 'email', 'wallet_balance'])
        writer.writerow(['John Doe', 'john@example.com', '100.00'])
        writer.writerow(['Jane Smith', 'jane@example.com', '150.50'])
        writer.writerow(['', '', '# Note: All fields are required'])
        writer.writerow(['', '', '# Email must be unique'])
        writer.writerow(['', '', '# Wallet balance must be positive'])
        writer.writerow(['', '', '# Maximum 10 users allowed in total'])

        return response
    except Exception as e:
        messages.error(request, f'Error downloading template: {str(e)}')
        return redirect('csv_upload')


def download_report(request, upload_id):
    """Download error report"""
    try:
        upload = get_object_or_404(CSVUpload, id=upload_id)

        if not upload.error_report:
            messages.error(request, 'No error report available for this upload.')
            return redirect('upload_status', upload_id=upload_id)

        response = HttpResponse(upload.error_report, content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="error_report_{upload_id}.csv"'
        return response
    except Exception as e:
        messages.error(request, f'Error downloading report: {str(e)}')
        return redirect('upload_status', upload_id=upload_id)