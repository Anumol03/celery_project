from django.db import models
from django.utils import timezone
from django.core.exceptions import ValidationError
from decimal import Decimal


class User(models.Model):
    name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    wallet_balance = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    is_expired = models.BooleanField(default=False)
    expired_date = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "User"
        verbose_name_plural = "Users"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.email})"

    def clean(self):
        # Validate wallet balance is not negative
        if self.wallet_balance < Decimal('0'):
            raise ValidationError({'wallet_balance': 'Wallet balance cannot be negative.'})

    def save(self, *args, **kwargs):
        # Check max users limit only when creating new users
        if not self.pk and User.objects.count() >= 10:
            raise ValidationError("Maximum 10 members allowed. Cannot create more users.")

        self.full_clean()  # Run model validation
        super().save(*args, **kwargs)

    def mark_expired(self):
        """Mark user as expired and handle balance logic"""
        from django.db import transaction
        from .tasks import notify_users_task, update_user_balances_task

        with transaction.atomic():
            if self.is_expired:
                return False, "User is already expired"

            self.is_expired = True
            self.expired_date = timezone.now()
            self.save()

            # Create notification
            Notification.objects.create(
                message=f"User {self.name} marked as expired. ₹1 deducted from all active users.",
                notification_type='user_expired'
            )

            # Trigger celery task to update balances and notify
            update_user_balances_task.delay(self.id, 'deduct')
            notify_users_task.delay(self.id, 'expired')

            return True, "User marked as expired successfully"

    def revert_to_alive(self):
        """Revert user to alive and refund ₹1"""
        from django.db import transaction
        from .tasks import notify_users_task, update_user_balances_task

        with transaction.atomic():
            if not self.is_expired:
                return False, "User is already alive"

            self.is_expired = False
            self.expired_date = None
            self.save()

            # Create notification
            Notification.objects.create(
                message=f"User {self.name} reverted to active. ₹1 refunded to all active users.",
                notification_type='user_reactivated'
            )

            # Trigger celery task to update balances and notify
            update_user_balances_task.delay(self.id, 'refund')
            notify_users_task.delay(self.id, 'reverted')

            return True, "User reverted to alive successfully"


class CSVUpload(models.Model):
    UPLOAD_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        ('partial', 'Partial Success'),
    ]

    file = models.FileField(upload_to='csv_uploads/')
    original_filename = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=20, choices=UPLOAD_STATUS_CHOICES, default='pending')
    total_rows = models.IntegerField(default=0)
    successful_rows = models.IntegerField(default=0)
    failed_rows = models.IntegerField(default=0)
    error_report = models.FileField(upload_to='error_reports/', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True,null=True,blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "CSV Upload"
        verbose_name_plural = "CSV Uploads"
        ordering = ['-created_at']

    def __str__(self):
        return f"CSV Upload - {self.original_filename or self.file.name} - {self.created_at.strftime('%Y-%m-%d %H:%M')}"

    def save(self, *args, **kwargs):
        # Store original filename when file is first saved
        if self.file and not self.original_filename:
            self.original_filename = self.file.name
        super().save(*args, **kwargs)


class Notification(models.Model):
    NOTIFICATION_TYPES = [
        ('user_expired', 'User Expired'),
        ('user_reactivated', 'User Reactivated'),
        ('csv_upload', 'CSV Upload'),
        ('system', 'System'),
    ]

    message = models.TextField()
    notification_type = models.CharField(max_length=20, choices=NOTIFICATION_TYPES, default='system')
    read = models.BooleanField(default=False)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Notification"
        verbose_name_plural = "Notifications"
        ordering = ['-timestamp']

    def __str__(self):
        return f"{self.notification_type}: {self.message[:50]}..."

    def mark_as_read(self):
        self.read = True
        self.save()