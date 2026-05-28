from rest_framework import serializers
from .models import Client, DataSource, NormalizedRecord, AuditLog, RawRecord


class ClientSerializer(serializers.ModelSerializer):
    class Meta:
        model = Client
        fields = ['id', 'name', 'timezone', 'created_at']


class DataSourceSerializer(serializers.ModelSerializer):
    class Meta:
        model = DataSource
        fields = ['id', 'client', 'source_type', 'file_name', 'ingested_at',
                  'parse_status', 'parse_error', 'row_count', 'failed_count']


class NormalizedRecordSerializer(serializers.ModelSerializer):
    source_type = serializers.CharField(source='raw_record.source.source_type', read_only=True)
    file_name = serializers.CharField(source='raw_record.source.file_name', read_only=True)
    client_name = serializers.CharField(source='client.name', read_only=True)
    reviewed_by_name = serializers.CharField(source='reviewed_by.username', read_only=True, default=None)
    scope_display = serializers.CharField(source='get_scope_display', read_only=True)
    category_display = serializers.CharField(source='get_category_display', read_only=True)

    class Meta:
        model = NormalizedRecord
        fields = [
            'id', 'client', 'client_name', 'scope', 'scope_display',
            'category', 'category_display', 'description',
            'activity_value', 'activity_unit', 'normalized_value_kwh', 'co2e_kg',
            'period_start', 'period_end', 'source_location', 'vendor_or_supplier',
            'review_status', 'reviewed_by', 'reviewed_by_name', 'reviewed_at', 'review_notes',
            'is_suspicious', 'suspicious_reason', 'is_edited', 'is_locked',
            'source_type', 'file_name', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'is_locked']


class AuditLogSerializer(serializers.ModelSerializer):
    actor_name = serializers.CharField(source='actor.username', read_only=True)

    class Meta:
        model = AuditLog
        fields = ['id', 'action', 'actor_name', 'timestamp', 'before_json', 'after_json', 'notes']


class RawRecordFailureSerializer(serializers.ModelSerializer):
    class Meta:
        model = RawRecord
        fields = ['id', 'row_number', 'parse_error', 'raw_json', 'created_at']
