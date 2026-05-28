from django.utils import timezone
from django.contrib.auth import authenticate
from rest_framework import viewsets, status
from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.authtoken.models import Token

from .models import Client, DataSource, RawRecord, NormalizedRecord, AuditLog
from .serializers import (
    ClientSerializer, DataSourceSerializer,
    NormalizedRecordSerializer, AuditLogSerializer
)
from .parsers import parse_sap, parse_utility, parse_travel


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
@api_view(['POST'])
@permission_classes([AllowAny])
def login_view(request):
    username = request.data.get('username')
    password = request.data.get('password')
    user = authenticate(username=username, password=password)
    if user:
        token, _ = Token.objects.get_or_create(user=user)
        return Response({'token': token.key, 'username': user.username})
    return Response({'error': 'Invalid credentials'}, status=400)


@api_view(['POST'])
def logout_view(request):
    request.user.auth_token.delete()
    return Response({'detail': 'Logged out'})


@api_view(['GET'])
def me_view(request):
    return Response({'username': request.user.username, 'id': request.user.id})


# ---------------------------------------------------------------------------
# Clients
# ---------------------------------------------------------------------------
class ClientViewSet(viewsets.ModelViewSet):
    queryset = Client.objects.all()
    serializer_class = ClientSerializer


# ---------------------------------------------------------------------------
# Ingestion endpoint
# ---------------------------------------------------------------------------
PARSER_MAP = {
    'SAP': parse_sap,
    'UTILITY': parse_utility,
    'TRAVEL': parse_travel,
}


@api_view(['POST'])
def ingest(request):
    """
    POST /api/ingest/
    Form fields:
      - source_type: SAP | UTILITY | TRAVEL
      - client_id: UUID
      - file: uploaded CSV/flat file
    """
    source_type = request.data.get('source_type', '').upper()
    client_id = request.data.get('client_id')
    uploaded_file = request.FILES.get('file')

    if source_type not in PARSER_MAP:
        return Response({'error': f'Invalid source_type. Choose from {list(PARSER_MAP)}'}, status=400)
    if not client_id:
        return Response({'error': 'client_id is required'}, status=400)
    if not uploaded_file:
        return Response({'error': 'file is required'}, status=400)

    try:
        client = Client.objects.get(id=client_id)
    except Client.DoesNotExist:
        return Response({'error': 'Client not found'}, status=404)

    content = uploaded_file.read().decode('utf-8', errors='replace')

    data_source = DataSource.objects.create(
        client=client,
        source_type=source_type,
        file_name=uploaded_file.name,
        ingested_by=request.user,
        parse_status='PENDING',
    )

    parser = PARSER_MAP[source_type]
    try:
        records, errors = parser(content)
    except Exception as e:
        data_source.parse_status = 'FAILED'
        data_source.parse_error = str(e)
        data_source.save()
        return Response({'error': f'Parse failed: {e}'}, status=500)

    created = 0
    for rec in records:
        raw = RawRecord.objects.create(
            source=data_source,
            raw_json=rec['raw'],
            row_number=rec['row_number'],
            parse_status='SUCCESS',
        )
        NormalizedRecord.objects.create(
            raw_record=raw,
            client=client,
            scope=rec['scope'],
            category=rec['category'],
            description=rec.get('description', ''),
            activity_value=rec['activity_value'],
            activity_unit=rec['activity_unit'],
            normalized_value_kwh=rec.get('normalized_value_kwh'),
            co2e_kg=rec['co2e_kg'],
            period_start=rec['period_start'],
            period_end=rec['period_end'],
            source_location=rec.get('source_location', ''),
            vendor_or_supplier=rec.get('vendor_or_supplier', ''),
            is_suspicious=rec.get('is_suspicious', False),
            suspicious_reason=rec.get('suspicious_reason', ''),
        )
        created += 1

    for err in errors:
        RawRecord.objects.create(
            source=data_source,
            raw_json=err.get('raw', {}),
            row_number=err['row_number'],
            parse_status='FAILED',
            parse_error=err['error'],
        )

    data_source.parse_status = 'PARTIAL' if errors else 'SUCCESS'
    data_source.row_count = created
    data_source.failed_count = len(errors)
    data_source.save()

    return Response({
        'ingested': created,
        'failed': len(errors),
        'source_id': str(data_source.id),
        'errors': errors[:10],
    }, status=201)


# ---------------------------------------------------------------------------
# Records dashboard
# ---------------------------------------------------------------------------
@api_view(['GET'])
def records_list(request):
    """GET /api/records/?client=<id>&scope=&status=&source_type=&suspicious="""
    qs = NormalizedRecord.objects.select_related(
        'client', 'raw_record__source', 'reviewed_by'
    ).order_by('-created_at')

    client_id = request.query_params.get('client')
    if client_id:
        qs = qs.filter(client_id=client_id)

    scope = request.query_params.get('scope')
    if scope:
        qs = qs.filter(scope=scope)

    review_status = request.query_params.get('status')
    if review_status:
        qs = qs.filter(review_status=review_status)

    source_type = request.query_params.get('source_type')
    if source_type:
        qs = qs.filter(raw_record__source__source_type=source_type)

    suspicious = request.query_params.get('suspicious')
    if suspicious == 'true':
        qs = qs.filter(is_suspicious=True)

    serializer = NormalizedRecordSerializer(qs[:500], many=True)
    return Response(serializer.data)


@api_view(['GET'])
def record_detail(request, pk):
    try:
        rec = NormalizedRecord.objects.select_related(
            'client', 'raw_record__source', 'reviewed_by'
        ).get(pk=pk)
    except NormalizedRecord.DoesNotExist:
        return Response({'error': 'Not found'}, status=404)
    return Response(NormalizedRecordSerializer(rec).data)


@api_view(['POST'])
def review_record(request, pk):
    """
    POST /api/records/<id>/review/
    Body: { "action": "APPROVE" | "FLAG", "notes": "..." }
    """
    try:
        rec = NormalizedRecord.objects.get(pk=pk)
    except NormalizedRecord.DoesNotExist:
        return Response({'error': 'Not found'}, status=404)

    if rec.is_locked:
        return Response({'error': 'Record is locked for audit'}, status=400)

    action = request.data.get('action', '').upper()
    notes = request.data.get('notes', '')

    if action not in ('APPROVE', 'FLAG'):
        return Response({'error': 'action must be APPROVE or FLAG'}, status=400)

    before = NormalizedRecordSerializer(rec).data

    rec.review_status = 'APPROVED' if action == 'APPROVE' else 'FLAGGED'
    rec.reviewed_by = request.user
    rec.reviewed_at = timezone.now()
    rec.review_notes = notes
    rec.save()

    AuditLog.objects.create(
        record=rec,
        action=action,
        actor=request.user,
        before_json=dict(before),
        after_json=NormalizedRecordSerializer(rec).data,
        notes=notes,
    )

    return Response(NormalizedRecordSerializer(rec).data)


@api_view(['GET'])
def record_audit(request, pk):
    try:
        rec = NormalizedRecord.objects.get(pk=pk)
    except NormalizedRecord.DoesNotExist:
        return Response({'error': 'Not found'}, status=404)
    logs = AuditLog.objects.filter(record=rec).order_by('-timestamp')
    return Response(AuditLogSerializer(logs, many=True).data)


# ---------------------------------------------------------------------------
# Summary / stats
# ---------------------------------------------------------------------------
@api_view(['GET'])
def summary(request):
    client_id = request.query_params.get('client')
    qs = NormalizedRecord.objects.all()
    if client_id:
        qs = qs.filter(client_id=client_id)

    total = qs.count()
    pending = qs.filter(review_status='PENDING').count()
    approved = qs.filter(review_status='APPROVED').count()
    flagged = qs.filter(review_status='FLAGGED').count()
    suspicious = qs.filter(is_suspicious=True).count()

    from django.db.models import Sum
    scope1 = qs.filter(scope=1).aggregate(Sum('co2e_kg'))['co2e_kg__sum'] or 0
    scope2 = qs.filter(scope=2).aggregate(Sum('co2e_kg'))['co2e_kg__sum'] or 0
    scope3 = qs.filter(scope=3).aggregate(Sum('co2e_kg'))['co2e_kg__sum'] or 0

    return Response({
        'total_records': total,
        'pending': pending,
        'approved': approved,
        'flagged': flagged,
        'suspicious': suspicious,
        'scope1_co2e_kg': round(scope1, 2),
        'scope2_co2e_kg': round(scope2, 2),
        'scope3_co2e_kg': round(scope3, 2),
        'total_co2e_kg': round(scope1 + scope2 + scope3, 2),
    })


# ---------------------------------------------------------------------------
# Ingestion history
# ---------------------------------------------------------------------------
@api_view(['GET'])
def ingestion_history(request):
    client_id = request.query_params.get('client')
    qs = DataSource.objects.select_related('client', 'ingested_by').order_by('-ingested_at')
    if client_id:
        qs = qs.filter(client_id=client_id)
    return Response(DataSourceSerializer(qs[:100], many=True).data)


@api_view(['GET'])
def failed_rows(request, source_id):
    """GET /api/sources/<id>/failures/ — returns all failed raw rows for a source."""
    rows = RawRecord.objects.filter(
        source_id=source_id, parse_status='FAILED'
    ).order_by('row_number')
    data = [{'row_number': r.row_number, 'error': r.parse_error, 'raw': r.raw_json} for r in rows]
    return Response(data)


# ---------------------------------------------------------------------------
# Edit a record value (flags is_edited, writes audit log)
# ---------------------------------------------------------------------------
@api_view(['PATCH'])
def edit_record(request, pk):
    """
    PATCH /api/records/<id>/edit/
    Body: { "co2e_kg": 123.4, "notes": "corrected fuel type" }
    Only co2e_kg and activity_value are editable post-ingestion.
    """
    try:
        rec = NormalizedRecord.objects.get(pk=pk)
    except NormalizedRecord.DoesNotExist:
        return Response({'error': 'Not found'}, status=404)

    if rec.is_locked:
        return Response({'error': 'Record is locked'}, status=400)

    before = NormalizedRecordSerializer(rec).data
    changed = False

    if 'co2e_kg' in request.data:
        rec.co2e_kg = float(request.data['co2e_kg'])
        changed = True
    if 'activity_value' in request.data:
        rec.activity_value = float(request.data['activity_value'])
        changed = True

    if changed:
        rec.is_edited = True
        rec.review_status = 'PENDING'  # edited records go back to pending
        rec.save()
        AuditLog.objects.create(
            record=rec,
            action='EDITED',
            actor=request.user,
            before_json=dict(before),
            after_json=NormalizedRecordSerializer(rec).data,
            notes=request.data.get('notes', ''),
        )

    return Response(NormalizedRecordSerializer(rec).data)


# ---------------------------------------------------------------------------
# Bulk approve
# ---------------------------------------------------------------------------
@api_view(['POST'])
def bulk_review(request):
    """
    POST /api/records/bulk-review/
    Body: { "ids": [...], "action": "APPROVE" | "FLAG", "notes": "..." }
    """
    ids = request.data.get('ids', [])
    action = request.data.get('action', '').upper()
    notes = request.data.get('notes', '')

    if action not in ('APPROVE', 'FLAG'):
        return Response({'error': 'action must be APPROVE or FLAG'}, status=400)

    if not ids:
        return Response({'error': 'ids list is required'}, status=400)

    records = NormalizedRecord.objects.filter(id__in=ids, is_locked=False)
    updated = 0
    for rec in records:
        before = NormalizedRecordSerializer(rec).data
        rec.review_status = 'APPROVED' if action == 'APPROVE' else 'FLAGGED'
        rec.reviewed_by = request.user
        rec.reviewed_at = timezone.now()
        rec.review_notes = notes
        rec.save()
        AuditLog.objects.create(
            record=rec, action=f'BULK_{action}', actor=request.user,
            before_json=dict(before),
            after_json=NormalizedRecordSerializer(rec).data,
            notes=notes,
        )
        updated += 1

    return Response({'updated': updated})
