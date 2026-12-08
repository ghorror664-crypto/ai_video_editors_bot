import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDownToLine, ArrowRight, Check, CheckCircle2, ChevronDown, CircleHelp, Clapperboard, Clock3, FileVideo2, Film, FolderPlus, LayoutDashboard, LoaderCircle, LogOut, MoreHorizontal, Play, Plus, RotateCcw, Scissors, Settings2, Sparkles, Subtitles, Upload, UserRound, WandSparkles, X } from 'lucide-react';
import { apiUrl, authenticate, getToken, request, setToken, type Asset, type Job, type Project, type ProjectDetail, type User } from './api';

const API = '/api/v1';

function formatDuration(seconds: number) {
  const minutes = Math.floor(seconds / 60);
  const remainder = Math.floor(seconds % 60);
  return `${minutes}:${String(remainder).padStart(2, '0')}`;
}
function formatSize(bytes: number) { return `${(bytes / 1024 / 1024).toFixed(1)} MB`; }
function friendlyDate(value: string) { return new Intl.DateTimeFormat('uz-UZ', { day: 'numeric', month: 'short' }).format(new Date(value)); }

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProject, setActiveProject] = useState<ProjectDetail | null>(null);
  const [activePage, setActivePage] = useState<'home' | 'projects' | 'profile'>('home');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [modal, setModal] = useState(false);
  const [projectName, setProjectName] = useState('');
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [asset, setAsset] = useState<Asset | null>(null);
  const [targets, setTargets] = useState<string[]>(['long', 'shorts']);
  const [style, setStyle] = useState<'clean' | 'energetic'>('clean');
  const [currentJob, setCurrentJob] = useState<Job | null>(null);
  const [jobBusy, setJobBusy] = useState(false);
  const [previewUrl, setPreviewUrl] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);

  const refreshProjects = useCallback(async () => {
    const result = await request<Project[]>(`${API}/projects`);
    setProjects(result);
    return result;
  }, []);

  const loadProject = useCallback(async (id: string) => {
    const detail = await request<ProjectDetail>(`${API}/projects/${id}`);
    setActiveProject(detail);
    setProjects((current) => current.map((item) => item.id === detail.id ? { ...item, asset_count: detail.assets.length, job_count: detail.jobs.length } : item));
    if (detail.jobs.length) setCurrentJob(detail.jobs[0]);
  }, []);

  useEffect(() => {
    const tg = window.Telegram?.WebApp;
    tg?.ready(); tg?.expand();
    const initData = tg?.initData;
    if (!initData) { setLoading(false); return; }
    authenticate(initData).then(async (session) => {
      setUser(session.user);
      const list = await refreshProjects();
      if (list.length) await loadProject(list[0].id);
    }).catch((cause: Error) => setError(cause.message)).finally(() => setLoading(false));
  }, [loadProject, refreshProjects]);

  useEffect(() => {
    if (!currentJob || !['pending', 'queued', 'analyzing', 'editing', 'rendering'].includes(currentJob.status)) return;
    const timer = window.setInterval(async () => {
      try {
        const latest = await request<Job>(`${API}/jobs/${currentJob.id}`);
        setCurrentJob(latest);
        if (activeProject) await loadProject(activeProject.id);
      } catch (cause) { setError((cause as Error).message); }
    }, 3000);
    return () => window.clearInterval(timer);
  }, [activeProject, currentJob, loadProject]);

  const completedJobs = useMemo(() => projects.reduce((sum, project) => sum + project.job_count, 0), [projects]);

  async function createProject(event: React.FormEvent) {
    event.preventDefault();
    setError('');
    try {
      const created = await request<Project>(`${API}/projects`, { method: 'POST', body: JSON.stringify({ title: projectName.trim() || 'Yangi loyiha' }) });
      setModal(false); setProjectName(''); setAsset(null); setCurrentJob(null);
      await refreshProjects(); await loadProject(created.id);
      setActivePage('projects');
    } catch (cause) { setError((cause as Error).message); }
  }

  async function uploadVideo(file: File) {
    if (!activeProject) { setError('Avval loyiha yarating.'); return; }
    if (file.size > 500 * 1024 * 1024) { setError('Video hajmi 500 MB dan oshmasligi kerak.'); return; }
    setError(''); setUploading(true); setUploadProgress(0); setAsset(null); setCurrentJob(null);
    try {
      const init = await request<{ upload_id: string; upload_url: string; method: 'PUT' | 'POST'; headers: Record<string, string>; fields: Record<string, string> }>(`${API}/projects/${activeProject.id}/uploads`, {
        method: 'POST', body: JSON.stringify({ filename: file.name, content_type: file.type || 'video/mp4', size_bytes: file.size }),
      });
      const localUpload = init.upload_url.startsWith('/');
      await new Promise<void>((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open(init.method, localUpload ? apiUrl(init.upload_url) : init.upload_url);
        Object.entries(init.headers).forEach(([name, value]) => xhr.setRequestHeader(name, value));
        if (localUpload && getToken()) xhr.setRequestHeader('Authorization', `Bearer ${getToken()}`);
        xhr.upload.onprogress = (event) => { if (event.lengthComputable) setUploadProgress(Math.round(event.loaded * 100 / event.total)); };
        xhr.onload = () => xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error(`Upload failed (${xhr.status}).`));
        xhr.onerror = () => reject(new Error('Video upload could not connect.'));
        if (init.method === 'POST') {
          const form = new FormData();
          Object.entries(init.fields).forEach(([name, value]) => form.append(name, value));
          form.append('file', file);
          xhr.send(form);
        } else xhr.send(file);
      });
      const saved = await request<Asset>(`${API}/uploads/${init.upload_id}/complete`, { method: 'POST' });
      setAsset(saved);
      await loadProject(activeProject.id);
    } catch (cause) { setError((cause as Error).message); }
    finally { setUploading(false); }
  }

  async function startEditing() {
    if (!asset || !targets.length) return;
    setError(''); setJobBusy(true);
    try {
      const job = await request<Job>(`${API}/assets/${asset.id}/jobs`, { method: 'POST', body: JSON.stringify({ targets, style }) });
      setCurrentJob(job); await refreshProjects();
    } catch (cause) { setError((cause as Error).message); }
    finally { setJobBusy(false); }
  }

  async function retryEditing(jobId: string) {
    setError(''); setJobBusy(true);
    try {
      const job = await request<Job>(`${API}/jobs/${jobId}/retry`, { method: 'POST' });
      setCurrentJob(job);
      if (activeProject) await loadProject(activeProject.id);
      await refreshProjects();
    } catch (cause) { setError((cause as Error).message); }
    finally { setJobBusy(false); }
  }

  async function download(url: string, filename: string) {
    if (url.startsWith('http')) { window.open(url, '_blank', 'noopener,noreferrer'); return; }
    try {
      const response = await fetch(apiUrl(url), { headers: { Authorization: `Bearer ${getToken()}` } });
      if (!response.ok) throw new Error('Yuklab olishda xatolik.');
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement('a'); anchor.href = objectUrl; anchor.download = filename; anchor.click();
      URL.revokeObjectURL(objectUrl);
    } catch (cause) { setError((cause as Error).message); }
  }

  async function preview(url: string) {
    try {
      if (url.startsWith('http')) { setPreviewUrl(url); return; }
      const response = await fetch(apiUrl(url), { headers: { Authorization: `Bearer ${getToken()}` } });
      if (!response.ok) throw new Error('Videoni ko‘rib bo‘lmadi.');
      setPreviewUrl(URL.createObjectURL(await response.blob()));
    } catch (cause) { setError((cause as Error).message); }
  }

  function closePreview() {
    if (previewUrl.startsWith('blob:')) URL.revokeObjectURL(previewUrl);
    setPreviewUrl('');
  }

  function toggleTarget(value: string) { setTargets((current) => current.includes(value) ? current.filter((x) => x !== value) : [...current, value]); }
  function exit() { setToken(''); setUser(null); setProjects([]); setActiveProject(null); }

  if (loading) return <div className="boot"><div className="brand-mark"><Film size={23} /></div><LoaderCircle className="spin" size={18} /><span>Frame yuklanmoqda</span></div>;
  if (!window.Telegram?.WebApp?.initData) return <div className="launch-screen"><div className="brand-mark big"><Film size={28} /></div><p className="eyebrow">TELEGRAM MINI APP</p><h1>Frame AI<br />Video Editor</h1><p>Videongizni YouTube va Shorts uchun tayyorlang.</p><div className="launch-note"><CircleHelp size={18} /><span>Botni ochib, <b>Ilovani ochish</b> tugmasini bosing.</span></div></div>;
  if (!user) return <div className="launch-screen"><div className="brand-mark big"><Film size={28} /></div><h2>Kirish amalga oshmadi</h2><p>{error || 'Telegram ma’lumotlarini tekshirib bo‘lmadi.'}</p><button className="button primary" onClick={() => window.location.reload()}>Qayta urinish</button></div>;

  return (
    <div className="app-shell">
      <header className="topbar">
        <button className="brand" onClick={() => { setActivePage('home'); setAsset(null); }}><span className="brand-mark"><Film size={19} /></span><span>frame<span className="brand-dot">.</span></span><span className="brand-ai">AI EDITOR</span></button>
        <div className="top-actions"><button className="help-button" aria-label="Yordam"><CircleHelp size={18} /></button><button className="avatar" title={user.first_name}>{user.photo_url ? <img src={user.photo_url} alt="" /> : user.first_name.slice(0, 1).toUpperCase()}</button></div>
      </header>
      <div className="layout">
        <aside className="sidebar">
          <button className={`nav-item ${activePage === 'home' ? 'selected' : ''}`} onClick={() => setActivePage('home')}><LayoutDashboard size={18} />Bosh sahifa</button>
          <button className={`nav-item ${activePage === 'projects' ? 'selected' : ''}`} onClick={() => setActivePage('projects')}><Clapperboard size={18} />Loyihalar</button>
          <button className={`nav-item ${activePage === 'profile' ? 'selected' : ''}`} onClick={() => setActivePage('profile')}><UserRound size={18} />Profil</button>
          <div className="sidebar-spacer" />
          <div className="sidebar-card"><div className="sidebar-icon"><Sparkles size={17} /></div><p>G‘oyangizni videoga aylantiring</p><span>AI montajni siz uchun bajaradi.</span></div>
          <div className="sidebar-user"><span className="mini-avatar">{user.first_name.slice(0, 1).toUpperCase()}</span><span className="user-meta"><b>{user.first_name}</b><small>@{user.username || 'telegram_user'}</small></span><button className="icon-button" onClick={exit} aria-label="Chiqish"><MoreHorizontal size={18} /></button></div>
        </aside>
        <main className="main-content">
          {activePage === 'profile' ? <ProfilePage user={user} onExit={exit} /> : (
            <>
              <section className="page-heading">
                <div><p className="eyebrow">{activePage === 'projects' ? 'ISH JOYI' : 'IJODIY STUDIYA'}</p><h1>{activePage === 'projects' ? 'Loyihalaringiz' : <>Videongizga <span className="gradient-text">yangi hayot</span> bering</>}</h1><p className="heading-sub">AI yordamida montaj qiling va YouTube uchun tayyorlab oling.</p></div>
                <button className="button primary new-project" onClick={() => setModal(true)}><Plus size={17} />Yangi loyiha</button>
              </section>
              {error && <div className="alert"><CircleHelp size={17} /><span>{error}</span><button onClick={() => setError('')}><X size={16} /></button></div>}
              {activePage === 'home' && <section className="stats-row">
                <div className="stat-card"><span className="stat-icon purple"><FolderPlus size={18} /></span><span className="stat-copy"><small>LOYIHALAR</small><b>{projects.length}</b></span></div>
                <div className="stat-card"><span className="stat-icon blue"><WandSparkles size={18} /></span><span className="stat-copy"><small>MONTAJLAR</small><b>{completedJobs}</b></span></div>
                <div className="stat-card"><span className="stat-icon green"><CheckCircle2 size={18} /></span><span className="stat-copy"><small>TAYYOR FORMATLAR</small><b>Long + Shorts</b></span></div>
              </section>}
              <section className="workspace-grid">
                <div className="editor-column">
                  {!activeProject || activePage === 'projects' && !activeProject ? <EmptyProject onCreate={() => setModal(true)} /> : (
                    <>
                      <div className="section-title"><div><h2>{activeProject?.title || 'Yangi loyiha'}</h2><span>Loyiha muharriri</span></div><button className="project-switch" onClick={() => setActivePage('projects')}><span>Loyihani tanlash</span><ChevronDown size={15} /></button></div>
                      {projects.length > 1 && activePage === 'projects' && <div className="project-list">{projects.map((project) => <button className={`project-row ${project.id === activeProject?.id ? 'active' : ''}`} key={project.id} onClick={() => loadProject(project.id)}><span className="project-file"><FileVideo2 size={18} /></span><span><b>{project.title}</b><small>{project.asset_count} video · {friendlyDate(project.created_at)}</small></span><ArrowRight size={17} /></button>)}</div>}
                      <div className="upload-card">
                        <div className="upload-title"><div><span className="step-number">01</span><h3>Videoni yuklang</h3></div><span className="file-limit">MP4, MOV, WEBM · 15 soniya–60 daqiqa · 500 MB gacha</span></div>
                        {!asset ? <button className={`drop-zone ${uploading ? 'upload-active' : ''}`} onClick={() => !uploading && fileRef.current?.click()} onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); const file = e.dataTransfer.files[0]; if (file) void uploadVideo(file); }}>
                          <span className="upload-icon">{uploading ? <LoaderCircle className="spin" size={22} /> : <Upload size={22} />}</span>
                          <b>{uploading ? 'Video yuklanmoqda…' : 'Videoni shu yerga tashlang'}</b><small>{uploading ? `${uploadProgress}% yuklandi` : 'yoki fayllardan tanlang'}</small>
                          <span className="upload-track"><span style={{ width: `${uploadProgress}%` }} /></span>
                        </button> : <div className="asset-row"><span className="asset-thumb"><Play size={20} fill="currentColor" /></span><div className="asset-info"><b>{asset.original_name}</b><small>{formatDuration(asset.duration_seconds)} · {asset.width}×{asset.height} · {formatSize(asset.size_bytes)}</small></div><span className="asset-ready"><Check size={16} />Yuklandi</span><button className="icon-button" onClick={() => setAsset(null)} aria-label="O‘chirish"><X size={17} /></button></div>}
                        <input ref={fileRef} type="file" accept="video/mp4,video/quicktime,video/webm,.mp4,.mov,.webm" hidden onChange={(e) => { const file = e.target.files?.[0]; if (file) void uploadVideo(file); e.currentTarget.value = ''; }} />
                      </div>
                      <div className="settings-card">
                        <div className="upload-title"><div><span className="step-number">02</span><h3>Natijani sozlang</h3></div><Settings2 size={18} className="muted" /></div>
                        <p className="field-label">Qaysi formatlar kerak?</p>
                        <div className="format-options">
                          <button className={`format-option ${targets.includes('long') ? 'selected' : ''}`} onClick={() => toggleTarget('long')}><span className="format-preview landscape"><span /></span><span className="format-copy"><b>YouTube Long</b><small>16:9 · To‘liq video</small></span><span className="selection-dot">{targets.includes('long') && <Check size={12} />}</span></button>
                          <button className={`format-option ${targets.includes('shorts') ? 'selected' : ''}`} onClick={() => toggleTarget('shorts')}><span className="format-preview portrait"><span /></span><span className="format-copy"><b>YouTube Shorts</b><small>9:16 · Qiziqarli lavhalar</small></span><span className="selection-dot">{targets.includes('shorts') && <Check size={12} />}</span></button>
                        </div>
                        <div className="style-row"><div><b>Montaj uslubi</b><small>AI sizning videongizga moslaydi</small></div><div className="segmented"><button className={style === 'clean' ? 'active' : ''} onClick={() => setStyle('clean')}>Toza</button><button className={style === 'energetic' ? 'active' : ''} onClick={() => setStyle('energetic')}>Jo‘shqin</button></div></div>
                        <div className="feature-chips"><span><Scissors size={13} />AI kesimlar</span><span><Subtitles size={13} />Avto subtitr</span><span><Sparkles size={13} />Ovoz balansi</span></div>
                        <button className="button primary process-button" disabled={!asset || !targets.length || jobBusy || !!currentJob && ['queued', 'analyzing', 'editing', 'rendering'].includes(currentJob.status)} onClick={() => void startEditing()}>{jobBusy ? <LoaderCircle className="spin" size={17} /> : <WandSparkles size={17} />}AI bilan montaj qilish<ArrowRight size={17} /></button>
                      </div>
                    </>
                  )}
                </div>
                <aside className="right-column">
                  {currentJob && <ProcessingCard job={currentJob} onDownload={download} onPreview={preview} onRetry={retryEditing} />}
                  <div className="ai-card"><div className="ai-card-top"><span className="ai-orb"><Sparkles size={17} /></span><span className="ai-badge">AI WORKSPACE</span></div><h3>Har bir kadr muhim</h3><p>AI videongizdagi mavzular, muhim lahzalar va sahnalarni tahlil qilib, eng kerakli montajni taklif qiladi.</p><div className="ai-divider" /><div className="ai-feature"><span><Scissors size={15} /></span><div><b>Keraksiz qismlarni kesish</b><small>Sukunat va takrorlarni aniqlash</small></div></div><div className="ai-feature"><span><Subtitles size={15} /></span><div><b>Avtomatik subtitr</b><small>Gapga mos, o‘qilishi oson matn</small></div></div><div className="ai-feature"><span><Clapperboard size={15} /></span><div><b>Qisqa lavhalar</b><small>Shorts uchun qiziqarli sahnalar</small></div></div></div>
                  <div className="recent-card"><div className="recent-heading"><h3>Oxirgi loyihalar</h3><button onClick={() => setActivePage('projects')}>Barchasi <ArrowRight size={14} /></button></div>{projects.length ? projects.slice(0, 4).map((project) => <button className="recent-row" key={project.id} onClick={() => { void loadProject(project.id); setActivePage('home'); setAsset(null); }}><span className="recent-icon"><Film size={16} /></span><span><b>{project.title}</b><small>{project.asset_count} video · {friendlyDate(project.created_at)}</small></span><MoreHorizontal size={16} /></button>) : <div className="recent-empty"><Clock3 size={18} /><span>Hali loyiha yo‘q</span></div>}</div>
                </aside>
              </section>
              <footer className="footer"><span>FRAME <span>AI VIDEO EDITOR</span></span><span>Telegram uchun yaratilgan <span className="footer-heart">✦</span></span></footer>
            </>
          )}
        </main>
      </div>
      {modal && <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) setModal(false); }}><form className="modal" onSubmit={createProject}><button className="modal-close" type="button" onClick={() => setModal(false)}><X size={18} /></button><span className="modal-symbol"><FolderPlus size={22} /></span><p className="eyebrow">YANGI ISH JOYI</p><h2>Loyiha yarating</h2><p>Videolaringiz va tayyor montajlar shu yerda saqlanadi.</p><label className="input-label">Loyiha nomi<input autoFocus value={projectName} onChange={(e) => setProjectName(e.target.value)} placeholder="Masalan, sayohat vlogi" maxLength={180} /></label><button className="button primary full" type="submit"><Plus size={16} />Loyiha yaratish</button></form></div>}
      {previewUrl && <div className="modal-backdrop preview-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) closePreview(); }}><div className="preview-modal"><button className="modal-close" onClick={closePreview}><X size={18} /></button><video src={previewUrl} controls autoPlay playsInline /></div></div>}
    </div>
  );
}

function EmptyProject({ onCreate }: { onCreate: () => void }) {
  return <div className="empty-state"><span className="empty-icon"><FolderPlus size={24} /></span><h2>Hali loyiha yo‘q</h2><p>Birinchi loyihangizni yarating va videongizni yuklang.</p><button className="button primary" onClick={onCreate}><Plus size={17} />Loyiha yaratish</button></div>;
}

function ProcessingCard({ job, onDownload, onPreview, onRetry }: { job: Job; onDownload: (url: string, name: string) => void; onPreview: (url: string) => void; onRetry: (jobId: string) => void }) {
  const labels: Record<string, string> = { pending: 'Navbatda', queued: 'Navbatda', analyzing: 'AI tahlil qilyapti', editing: 'Montaj rejasi tayyorlanmoqda', rendering: 'Video render qilinmoqda', completed: 'Tayyor', failed: 'Xatolik' };
  const active = !['completed', 'failed'].includes(job.status);
  return <div className="processing-card"><div className="processing-top"><span className={`processing-icon ${active ? 'running' : job.status}`}>
    {job.status === 'completed' ? <CheckCircle2 size={18} /> : job.status === 'failed' ? <CircleHelp size={18} /> : <LoaderCircle className="spin" size={18} />}
  </span><div><small>VIDEO MONTAJI</small><b>{labels[job.status] ?? job.status}</b></div><span className="processing-percent">{job.progress}%</span></div><div className="progress-track"><span style={{ width: `${job.progress}%` }} /></div><p className="processing-stage">{job.error || job.stage}</p>{job.status === 'failed' && <button className="button secondary retry-button" onClick={() => onRetry(job.id)}><RotateCcw size={14} />Qayta urinish</button>}
    {job.outputs.length > 0 && <div className="output-list">{job.outputs.map((output, index) => <div className="output-item" key={output.id}><span className="output-type">{output.target === 'long' ? '16:9' : '9:16'}</span><span><b>{output.target === 'long' ? 'YouTube Long' : `Shorts lavha ${index + 1}`}</b><small>MP4 · {formatDuration(output.duration_seconds)}</small></span><button className="download-button" aria-label="Ko‘rish" onClick={() => onPreview(output.preview_url)}><Play size={15} /></button><button className="download-button" aria-label="Yuklab olish" onClick={() => onDownload(output.download_url, `frame-${output.target}-${index + 1}.mp4`)}><ArrowDownToLine size={16} /></button></div>)}</div>}
  </div>;
}

function ProfilePage({ user, onExit }: { user: User; onExit: () => void }) {
  return <section className="profile-page"><p className="eyebrow">HISOB</p><h1>Profil</h1><div className="profile-card"><span className="profile-avatar">{user.photo_url ? <img src={user.photo_url} alt="" /> : user.first_name.slice(0, 1).toUpperCase()}</span><div><h2>{user.first_name}</h2><p>@{user.username || 'Telegram user'}</p><small>Telegram ID · {user.telegram_id}</small></div></div><button className="button secondary" onClick={onExit}><LogOut size={16} />Chiqish</button></section>;
}
