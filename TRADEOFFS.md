from django.db import models
from django.contrib.auth.models import User
import uuid


class Client(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    timezone = models.CharField(max_length=64, default='UTC')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


SOURCE_TYPE_CHOICES = [
    ('SAP', 'SAP Fuel & Procurement'),
    ('UTILITY', 'Utility Electricity'),
    ('TRAVEL', 'Corporate Travel'),
]

PARSE_STATUS_CHOICES = [
    ('PENDING', 'Pending'),
    ('SUCCESS', 'Success'),
    ('FAILED', 'Failed'),
    ('PARTIAL', 'Partial'),
]


class DataSource(models.Model):
    """Tracks each file upload / ingestion event."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='data_sources')
    source_type = models.CharField(max_length=16, choices=SOURCE_TYPE_CHOICES)
    file_name = models.CharField(max_length=512, blank=True)
    ingested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    ingested_at = models.DateTimeField(auto_now_add=True)
    parse_status = models.CharField(max_length=16, choices=PARSE_STATUS_CHOICES, default='PENDING')
    parse_error = models.TextField(blank=True)
    row_count = models.IntegerField(default=0)
    failed_count = models.IntegerField(default=0)

    def __str__(self):
        return f"{self.source_type} – {self.file_name} ({self.ingested_at.date()})"


class RawRecord(models.Model):
    """Stores the original parsed row exactly as received, before normalization."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(DataSource, on_delete=models.CASCADE, related_name='raw_records')
    raw_json = models.JSONField()  # original row, unmodified
    row_number = models.IntegerField()
    parse_status = models.CharField(max_length=16, choices=PARSE_STATUS_CHOICES, default='PENDING')
    parse_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Row {self.row_number} from {self.source}"


SCOPE_CHOICES = [
    (1, 'Scope 1 – Direct'),
    (2, 'Scope 2 – Indirect Electricity'),
    (3, 'Scope 3 – Value Chain'),
]

REVIEW_STATUS_CHOICES = [
    ('PENDING', 'Pending Review'),
    ('APPROVED', 'Approved'),
    ('FLAGGED', 'Flagged'),
]

CATEGORY_CHOICES = [
    # Scope 1
    ('FUEL_STATIONARY', 'Stationary Combustion (Fuel)'),
    ('FUEL_MOBILE', 'Mobile Combustion (Fleet)'),
    # Scope 2
    ('ELECTRICITY', 'Purchased Electricity'),
    # Scope 3
    ('TRAVEL_FLIGHT', 'Business Travel – Flight'),
    ('TRAVEL_HOTEL', 'Business Travel – Hotel'),
    ('TRAVEL_GROUND', 'Business Travel – Ground Transport'),
    ('PROCUREMENT', 'Purchased Goods & Services'),
]


class NormalizedRecord(models.Model):
    """
    The canonical, normalized emission record.
    One raw_record maps to one NormalizedRecord.
    All activity values are stored in their natural units,
    plus a normalized_value_kwh for electricity comparisons,
    plus co2e_kg as the final output.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    raw_record = models.OneToOneField(RawRecord, on_delete=models.CASCADE, related_name='normalized')
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='normalized_records')

    # Classification
    scope = models.IntegerField(choices=SCOPE_CHOICES)
    category = models.CharField(max_length=32, choices=CATEGORY_CHOICES)
    description = models.CharField(max_length=512, blank=True)

    # Activity data (original units preserved)
    activity_value = models.FloatField()
    activity_unit = models.CharField(max_length=32)  # e.g. 'L', 'kWh', 'km', 'nights'

    # Normalized outputs
    normalized_value_kwh = models.FloatField(null=True, blank=True)  # for electricity records
    co2e_kg = models.FloatField()  # final emission in kg CO2e

    # Time period
    period_start = models.DateField()
    period_end = models.DateField()

    # Source metadata (for traceability)
    source_location = models.CharField(max_length=256, blank=True)  # plant code, meter id, route
    vendor_or_supplier = models.CharField(max_length=256, blank=True)

    # Review workflow
    review_status = models.CharField(max_length=16, choices=REVIEW_STATUS_CHOICES, default='PENDING')
    reviewed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_records'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_notes = models.TextField(blank=True)

    # Flags
    is_suspicious = models.BooleanField(default=False)
    suspicious_reason = models.CharField(max_length=512, blank=True)
    is_edited = models.BooleanField(default=False)
    is_locked = models.BooleanField(default=False)  # locked after audit export

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.category} | {self.activity_value} {self.activity_unit} | {self.period_start}"


class AuditLog(models.Model):
    """Immutable log of every status change or edit to a NormalizedRecord."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(NormalizedRecord, on_delete=models.CASCADE, related_name='audit_logs')
    action = models.CharField(max_length=64)  # e.g. 'APPROVED', 'FLAGGED', 'EDITED', 'LOCKED'
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    timestamp = models.DateTimeField(auto_now_add=True)
    before_json = models.JSONField(null=True, blank=True)
    after_json = models.JSONField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        return f"{self.action} on {self.record_id} by {self.actor}"
