from celery import shared_task
from django.db import transaction
from django.core.cache import cache
from django.utils import timezone
import csv
import io
import json
from decimal import Decimal, InvalidOperation
from .models import User, CSVUpload


def update_upload_progress(upload_id, progress_data):
    """Update progress in Redis cache"""
    cache_key = f'upload_progress_{upload_id}'
    cache.set(cache_key, json.dumps(progress_data), 3600)  # 1 hour expiry


def get_upload_progress(upload_id):
    """Get progress from Redis cache"""
    cache_key = f'upload_progress_{upload_id}'
    data = cache.get(cache_key)
    if data:
        return json.loads(data)
    return None


def validate_user_row(row, row_number):
    """
    Validate a single user row and return detailed errors
    """
    errors = []
    row_lower = {k.lower(): v for k, v in row.items()}

    # Extract fields with case-insensitive access
    name = row_lower.get('name', '').strip()
    email = row_lower.get('email', '').strip().lower()
    wallet_balance_str = row_lower.get('wallet_balance', '').strip()

    # Validate name
    if not name:
        errors.append("Name is required")

    # Validate email
    if not email:
        errors.append("Email is required")
    elif '@' not in email:
        errors.append("Invalid email format")
    elif User.objects.filter(email=email).exists():
        errors.append("User with this email already exists")

    # Validate wallet balance
    if not wallet_balance_str:
        errors.append("Wallet balance is required")
    else:
        try:
            wallet_balance = Decimal(wallet_balance_str)
            if wallet_balance < 0:
                errors.append("Wallet balance cannot be negative")
        except (InvalidOperation, ValueError):
            errors.append("Invalid wallet balance format - must be a number")

    return errors, name, email, wallet_balance_str


@shared_task(bind=True)
def process_csv_upload_task(self, csv_upload_id):
    """
    Process CSV upload in background with progress tracking and detailed error reporting
    """
    csv_upload = CSVUpload.objects.get(id=csv_upload_id)

    # Initial progress
    progress_data = {
        'status': 'processing',
        'current_row': 0,
        'total_rows': 0,
        'successful_count': 0,
        'failed_count': 0,
        'message': 'Starting CSV processing...',
        'task_id': self.request.id
    }
    update_upload_progress(csv_upload_id, progress_data)

    csv_upload.status = 'processing'
    csv_upload.save()

    try:
        with transaction.atomic():
            csv_file = csv_upload.file
            decoded_file = csv_file.read().decode('utf-8')
            io_string = io.StringIO(decoded_file)

            # Case insensitive column mapping
            reader = csv.DictReader(io_string)
            rows = list(reader)  # Convert to list to count rows
            total_rows = len(rows)

            progress_data['total_rows'] = total_rows
            progress_data['message'] = f'Processing {total_rows} rows...'
            update_upload_progress(csv_upload_id, progress_data)

            fieldnames = [field.lower() for field in reader.fieldnames] if reader.fieldnames else []

            required_fields = ['name', 'email', 'wallet_balance']
            missing_fields = [field for field in required_fields if field not in fieldnames]

            if missing_fields:
                raise ValueError(f"Missing required fields in CSV header: {', '.join(missing_fields)}")

            errors = []
            users_to_create = []
            successful_count = 0

            # Check max users limit before processing
            current_user_count = User.objects.count()
            if current_user_count >= 10:
                raise ValueError("Maximum 10 members limit reached. Cannot add more users.")

            for i, row in enumerate(rows, start=1):
                try:
                    # Update progress
                    progress_data['current_row'] = i
                    progress_data['message'] = f'Processing row {i} of {total_rows}...'
                    update_upload_progress(csv_upload_id, progress_data)

                    # Validate the row and get detailed errors
                    row_errors, name, email, wallet_balance_str = validate_user_row(row, i)

                    if row_errors:
                        # Combine all errors for this row
                        combined_error = '; '.join(row_errors)
                        errors.append({
                            'row': i + 1,  # +1 for header row
                            'name': name,
                            'email': email,
                            'wallet_balance': wallet_balance_str,
                            'error': combined_error
                        })
                        progress_data['failed_count'] = len(errors)
                        update_upload_progress(csv_upload_id, progress_data)
                        continue

                    # Check max users limit during processing
                    if current_user_count + len(users_to_create) >= 10:
                        errors.append({
                            'row': i + 1,
                            'name': name,
                            'email': email,
                            'wallet_balance': wallet_balance_str,
                            'error': f'Maximum 10 members limit reached. This row would exceed the limit.'
                        })
                        progress_data['failed_count'] = len(errors)
                        update_upload_progress(csv_upload_id, progress_data)
                        continue

                    # Convert wallet balance
                    wallet_balance = Decimal(wallet_balance_str)

                    # Create user object
                    users_to_create.append(User(
                        name=name,
                        email=email,
                        wallet_balance=wallet_balance
                    ))
                    successful_count += 1

                    progress_data['successful_count'] = successful_count
                    update_upload_progress(csv_upload_id, progress_data)

                except Exception as e:
                    # Catch any unexpected errors
                    row_lower = {k.lower(): v for k, v in row.items()}
                    errors.append({
                        'row': i + 1,
                        'name': row_lower.get('name', ''),
                        'email': row_lower.get('email', ''),
                        'wallet_balance': row_lower.get('wallet_balance', ''),
                        'error': f'Unexpected error: {str(e)}'
                    })
                    progress_data['failed_count'] = len(errors)
                    update_upload_progress(csv_upload_id, progress_data)

            # Bulk create users if any are valid
            if users_to_create:
                User.objects.bulk_create(users_to_create)

            # Update CSV upload status
            csv_upload.total_rows = total_rows
            csv_upload.successful_rows = successful_count
            csv_upload.failed_rows = len(errors)

            if errors:
                # Create detailed error report
                error_csv = io.StringIO()
                fieldnames = ['row', 'name', 'email', 'wallet_balance', 'error']
                writer = csv.DictWriter(error_csv, fieldnames=fieldnames)
                writer.writeheader()
                for error in errors:
                    writer.writerow(error)

                from django.core.files.base import ContentFile
                csv_upload.error_report.save(
                    f'error_report_{csv_upload_id}.csv',
                    ContentFile(error_csv.getvalue().encode('utf-8'))
                )

                if successful_count > 0:
                    csv_upload.status = 'partial'
                    progress_data['status'] = 'partial'
                    progress_data[
                        'message'] = f'Completed with {len(errors)} errors. {successful_count} users created successfully.'
                else:
                    csv_upload.status = 'failed'
                    progress_data['status'] = 'failed'
                    progress_data['message'] = f'All {len(errors)} rows failed. No users were created.'
            else:
                csv_upload.status = 'completed'
                progress_data['status'] = 'completed'
                progress_data['message'] = f'All {successful_count} rows processed successfully!'

            csv_upload.completed_at = timezone.now()
            csv_upload.save()

            # Final progress update
            update_upload_progress(csv_upload_id, progress_data)

            print(f"CSV upload {csv_upload_id} processed. Success: {successful_count}, Failed: {len(errors)}")

            return {
                'successful_count': successful_count,
                'failed_count': len(errors),
                'status': csv_upload.status
            }

    except Exception as e:
        csv_upload.status = 'failed'
        csv_upload.completed_at = timezone.now()
        csv_upload.save()

        progress_data['status'] = 'failed'
        progress_data['message'] = f'Processing failed: {str(e)}'
        update_upload_progress(csv_upload_id, progress_data)

        print(f"CSV upload {csv_upload_id} failed: {str(e)}")
        raise


@shared_task
def update_user_balances_task(expired_user_id, action):
    """
    Update wallet balances when user is marked as expired or reverted
    """
    try:
        from django.db import transaction
        from django.db.models import F

        with transaction.atomic():
            expired_user = User.objects.get(id=expired_user_id)
            alive_users = User.objects.filter(is_expired=False).exclude(id=expired_user_id)

            if action == 'deduct':
                # Deduct ₹1 from all alive users who have sufficient balance
                users_to_update = alive_users.filter(wallet_balance__gte=1)
                users_to_update.update(wallet_balance=F('wallet_balance') - 1)
                print(f"Deducted ₹1 from {users_to_update.count()} users")

            elif action == 'refund':
                # Refund ₹1 to all alive users
                alive_users.update(wallet_balance=F('wallet_balance') + 1)
                print(f"Refunded ₹1 to {alive_users.count()} users")

    except Exception as e:
        print(f"Error updating balances: {str(e)}")
        raise


@shared_task
def notify_users_task(user_id, action):
    """
    Send notification about user status change
    """
    try:
        user = User.objects.get(id=user_id)

        if action == 'expired':
            message = f"User {user.name} ({user.email}) has been marked as expired. ₹1 has been deducted from all active users."
        elif action == 'reverted':
            message = f"User {user.name} ({user.email}) has been reverted to active status. ₹1 has been refunded to all active users."
        else:
            message = f"User {user.name} ({user.email}) status has been changed."

        print(f"NOTIFICATION: {message}")

    except Exception as e:
        print(f"Error sending notification: {str(e)}")