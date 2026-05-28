const BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';
function getToken() { return localStorage.getItem('token'); }

async function request(path, options = {}) {
  const res = await fetch(`${BASE}${path}`, {
    ...options,
    headers: { ...(options.headers || {}), Authorization: `Token ${getToken()}` },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(err.error || JSON.stringify(err));
  }
  return res.json();
}

export const api = {
  login: (u, p) => fetch(`${BASE}/auth/login/`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username: u, password: p }),
  }).then(r => r.json()),
  me: () => request('/auth/me/'),
  logout: () => request('/auth/logout/', { method: 'POST' }),

  getClients: () => request('/clients/'),
  createClient: (name) => request('/clients/', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  }),

  ingest: (formData) => fetch(`${BASE}/ingest/`, {
    method: 'POST', headers: { Authorization: `Token ${getToken()}` }, body: formData,
  }).then(r => r.json()),

  getIngestions: (clientId) => request(`/ingestions/${clientId ? '?client=' + clientId : ''}`),
  getFailedRows: (sourceId) => request(`/sources/${sourceId}/failures/`),

  getRecords: (params = {}) => request(`/records/?${new URLSearchParams(params).toString()}`),
  getRecord: (id) => request(`/records/${id}/`),

  reviewRecord: (id, action, notes) => request(`/records/${id}/review/`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, notes }),
  }),

  editRecord: (id, data) => request(`/records/${id}/edit/`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  }),

  bulkReview: (ids, action, notes) => request(`/records/bulk-review/`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ids, action, notes }),
  }),

  getAuditLog: (id) => request(`/records/${id}/audit/`),
  getSummary: (clientId) => request(`/summary/${clientId ? '?client=' + clientId : ''}`),
};
