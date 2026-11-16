'use client';

export const dynamic = 'force-dynamic';

import React, { useEffect, useRef, useState } from 'react';
import { useAuth } from '@/lib/auth';
import {
  approveItem,
  approveSource,
  createItem,
  createSource,
  createUrlSource,
  createVersion,
  getBrandProfile,
  getCapabilities,
  getIndexStatus,
  listItems,
  listSources,
  reindexKnowledge,
  rejectItem,
  rejectSource,
  updateBrandProfile,
  uploadFile,
} from '@/lib/api';
import type {
  BrandProfile,
  KnowledgeItem,
  KnowledgeType,
} from '@/lib/types';
import { useResource } from '@/lib/useResource';
import { useInFlight } from '@/lib/useInFlight';
import { absoluteTime, formatCount, humanLabel, identifierLabel, relativeTime, knowledgeTypeLabel, KNOWLEDGE_TYPES } from '@/lib/format';
import { useToast } from '@/components/ui/toast';
import { Card, CardContent, CardDescription, CardHeader, CardTitle, CardFooter } from '@/components/ui/card';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Dialog } from '@/components/ui/dialog';
import { Alert } from '@/components/ui/alert';
import { ErrorBlock, StaleBanner } from '@/components/ui/state-block';
import { LoadingSpinner } from '@/components/ui/spinner';
import { knowledgeStatusBadge } from '@/lib/colors';
import {
  BookOpen,
  Plus,
  Upload,
  Check,
  X,
  History,
  Shield,
  Layers,
  Sparkles,
  FileText,
  AlertCircle,
  Tag,
  Palette,
  Search,
  Zap,
  Globe,
} from 'lucide-react';

export default function KnowledgePage() {
  const { currentOrg } = useAuth();
  const { toast } = useToast();

  const [activeTab, setActiveTab] = useState<'ITEMS' | 'SOURCES' | 'PROFILE'>('ITEMS');
  const [urlInput, setUrlInput] = useState('');
  const [urlImporting, setUrlImporting] = useState(false);
  /**
   * One in-flight decision at a time, by id.
   *
   * Approving an item writes an auto-approved derivative and re-versions the graph, so a double
   * click does not merely repeat a harmless read — it can produce the rule twice.
   */
  const [busyId, setBusyId] = useState<string | null>(null);
  // React state is read before it re-renders, so two clicks in the same tick both pass a `busyId`
  // check. Approving twice for the same rule would create the rule twice.
  const flight = useInFlight();

  // Filter & Search
  const [filterType, setFilterType] = useState<string>('ALL');
  const [filterStatus, setFilterStatus] = useState<string>('ALL');
  const [search, setSearch] = useState('');

  // Modals
  const [createItemModal, setCreateItemModal] = useState(false);
  const [newItemType, setNewItemType] = useState<KnowledgeType>('FACT');
  const [newItemTitle, setNewItemTitle] = useState('');
  const [newItemBody, setNewItemBody] = useState('');
  const [itemSubmitting, setItemSubmitting] = useState(false);

  // Version modal
  const [versionModal, setVersionModal] = useState<KnowledgeItem | null>(null);
  const [newVersionBody, setNewVersionBody] = useState('');
  const [changeNote, setChangeNote] = useState('');
  const [versionSubmitting, setVersionSubmitting] = useState(false);

  // Upload source modal
  const [uploadSourceModal, setUploadSourceModal] = useState(false);
  const [sourceTitle, setSourceTitle] = useState('');
  const [sourceFile, setSourceFile] = useState<File | null>(null);
  const [sourceSubmitting, setSourceSubmitting] = useState(false);

  // Profile Form
  const [brandName, setBrandName] = useState('');
  const [brandDesc, setBrandDesc] = useState('');
  const [brandTone, setBrandTone] = useState('');
  const [brandColors, setBrandColors] = useState('');
  const [profileSaving, setProfileSaving] = useState(false);

  const knowledge = useResource(
    () =>
      Promise.all([
        listItems(),
        listSources(),
        // A profile that will not read is not the same fact as a workspace with no profile, and the
        // difference decides whether the form below should be filled in or stopped.
        getBrandProfile()
          .then((profile) => ({ profile, profileFailed: false }))
          .catch(() => ({ profile: null, profileFailed: true })),
      ]).then(([items, sources, prof]) => ({
        items,
        sources,
        profile: prof.profile,
        profileFailed: prof.profileFailed,
      })),
    {
      deps: [currentOrg?.id],
      isEmpty: (d) => d.items.length === 0 && d.sources.length === 0,
      // A QUEUED source is a page the worker has not finished fetching. Polling stops the moment
      // every source is PENDING, APPROVED, REJECTED or FAILED — a finished job is not a reason to
      // keep the tab hitting the API.
      pollMs: 3000,
      pollWhile: (d) => d.sources.some((s) => s.status === 'QUEUED'),
    }
  );
  const capabilities = useResource(getCapabilities);
  const maxUploadMb = capabilities.data?.max_upload_mb ?? 25;

  const items = knowledge.data?.items || [];
  const sources = knowledge.data?.sources || [];
  const profile = knowledge.data?.profile || null;
  const profileFailed = knowledge.data?.profileFailed ?? false;
  const loadAll = knowledge.refetch;

  /** Failures are reported as sentences, never as a blocking dialog a reviewer cannot dismiss. */
  const say = (err: any, fallback: string) => toast(err?.message || fallback, 'error');

  // The profile inputs are seeded once per workspace and then belong to the reviewer: a background
  // refetch must not overwrite a half-typed brand description.
  const profileSeeded = useRef(false);
  useEffect(() => {
    profileSeeded.current = false;
  }, [currentOrg?.id]);
  useEffect(() => {
    if (!profile || profileSeeded.current) return;
    profileSeeded.current = true;
    setBrandName(profile.name || '');
    setBrandDesc(profile.description || '');
    setBrandTone(JSON.stringify(profile.voice_tone || {}, null, 2));
    setBrandColors((profile.colors || []).join(', '));
  }, [profile]);

  const decideItem = async (id: string, approve: boolean) => {
    if (!flight.begin(`item:${id}`)) return;
    setBusyId(id);
    try {
      if (approve) await approveItem(id);
      else await rejectItem(id);
      toast(approve ? 'Approved: this rule is now authoritative evidence.' : 'Rejected: it no longer supports a claim.', 'success');
      await loadAll();
    } catch (err: any) {
      say(err, approve ? 'Approval failed.' : 'Rejection failed.');
    } finally {
      flight.end(`item:${id}`);
      setBusyId(null);
    }
  };

  const decideSource = async (id: string, approve: boolean) => {
    if (!flight.begin(`source:${id}`)) return;
    setBusyId(id);
    try {
      if (approve) await approveSource(id);
      else await rejectSource(id);
      toast(approve ? 'Source approved.' : 'Source rejected.', 'success');
      await loadAll();
    } catch (err: any) {
      say(err, approve ? 'Source approval failed.' : 'Source rejection failed.');
    } finally {
      flight.end(`source:${id}`);
      setBusyId(null);
    }
  };

  const handleCreateItem = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!flight.begin('create-item')) return;
    setItemSubmitting(true);
    try {
      await createItem({
        type: newItemType,
        title: newItemTitle,
        body: newItemBody,
        structured: {},
      });
      setCreateItemModal(false);
      setNewItemTitle('');
      setNewItemBody('');
      toast('Knowledge item created and waiting for approval.', 'success');
      await loadAll();
    } catch (err: any) {
      say(err, 'Failed to create item.');
    } finally {
      flight.end('create-item');
      setItemSubmitting(false);
    }
  };

  const handleQuickAddJudgeRule = async (type: KnowledgeType, title: string, body: string) => {
    if (!flight.begin(`quick:${title}`)) return;
    setBusyId(`quick:${title}`);
    try {
      const item = await createItem({
        type,
        title,
        body,
        structured: { term: title },
      });
      await approveItem(item.id);
      toast(`“${title}” added and approved as live evidence.`, 'success');
      await loadAll();
    } catch (err: any) {
      say(err, 'Quick add failed.');
    } finally {
      flight.end(`quick:${title}`);
      setBusyId(null);
    }
  };

  const handleCreateVersion = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!versionModal || versionSubmitting) return;
    setVersionSubmitting(true);
    try {
      const result = await createVersion(versionModal.id, {
        body: newVersionBody,
        change_note: changeNote,
      });
      setVersionModal(null);
      setNewVersionBody('');
      setChangeNote('');
      toast(
        `Version ${result.version} committed. Connected reviews are flagged in Change Impact.`,
        'success'
      );
      await loadAll();
    } catch (err: any) {
      say(err, 'Failed to update version.');
    } finally {
      setVersionSubmitting(false);
    }
  };

  const handleUploadSource = async (e: React.FormEvent) => {
    e.preventDefault();
    if (sourceSubmitting) return;
    if (sourceFile && sourceFile.size > maxUploadMb * 1024 * 1024) {
      // Refuse it here rather than upload it and read a 413 back: the reviewer keeps the file, and
      // the reason names the limit instead of the transport.
      toast(
        `${sourceFile.name} is ${(sourceFile.size / 1024 / 1024).toFixed(1)} MB — this host accepts ${maxUploadMb} MB.`,
        'error'
      );
      return;
    }
    setSourceSubmitting(true);
    try {
      let fileId: string | undefined = undefined;
      if (sourceFile) {
        const up = await uploadFile(sourceFile, 'knowledge');
        fileId = up.id;
      }
      await createSource(sourceTitle, 'DOCUMENT', fileId);
      setUploadSourceModal(false);
      setSourceTitle('');
      setSourceFile(null);
      toast(
        sourceFile
          ? 'Uploaded. The worker is reading it — watch its status on the Sources tab.'
          : 'Source recorded without an attachment; add a file to extract rules from it.',
        'info'
      );
      await loadAll();
    } catch (err: any) {
      say(err, 'Failed to upload source.');
    } finally {
      setSourceSubmitting(false);
    }
  };

  const handleImportUrl = async (e: React.FormEvent) => {
    e.preventDefault();
    if (urlImporting) return;
    setUrlImporting(true);
    try {
      await createUrlSource(urlInput.trim());
      setUrlInput('');
      toast('Queued. This page is fetched in the background and its rules arrive as pending items.', 'info');
      await loadAll();
    } catch (err: any) {
      say(err, 'URL import failed.');
    } finally {
      setUrlImporting(false);
    }
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (profileSaving) return;
    setProfileSaving(true);
    try {
      let parsedTone = {};
      try {
        parsedTone = JSON.parse(brandTone);
      } catch {
        parsedTone = { tone: brandTone };
      }
      const colors = brandColors
        .split(',')
        .map((c) => c.trim())
        .filter(Boolean);

      await updateBrandProfile({
        name: brandName,
        description: brandDesc,
        voice_tone: parsedTone,
        colors,
      });
      await loadAll();
      toast('Brand profile saved.', 'success');
    } catch (err: any) {
      say(err, 'Failed to update profile.');
    } finally {
      setProfileSaving(false);
    }
  };

  const filteredItems = items.filter((it) => {
    if (filterType !== 'ALL' && it.type !== filterType) return false;
    if (filterStatus !== 'ALL' && it.status !== filterStatus) return false;
    if (search && !it.title.toLowerCase().includes(search.toLowerCase()) && !it.body.toLowerCase().includes(search.toLowerCase()))
      return false;
    return true;
  });

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between border-b border-purple-900/40 pb-5">
        <div>
          <h1 className="text-2xl font-extrabold tracking-tight gold-gradient-text">
            Brand knowledge
          </h1>
          <p className="mt-1 text-xs text-purple-200/70">
            The approved facts, policies and terms every review is checked against.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            onClick={() => setUploadSourceModal(true)}
            className="gap-1.5 text-xs"
          >
            <Upload className="h-4 w-4" />
            Upload document
          </Button>
          <Button
            onClick={() => setCreateItemModal(true)}
            className="gap-1.5 text-xs font-bold shadow-gold-sm"
          >
            <Plus className="h-4 w-4" />
            Add rule
          </Button>
        </div>
      </div>

      {knowledge.isStale && <StaleBanner onRetry={knowledge.refetch} />}

      <RetrievalCoverage />

      {/* Demonstration rules — synthetic wording, approved on click */}
      <div className="p-3.5 rounded-2xl bg-gradient-to-r from-purple-950/80 via-ink-900 to-purple-950/50 border border-amber-500/30 flex flex-col md:flex-row md:items-center justify-between gap-3">
        <div className="flex items-start gap-2">
          <Zap className="h-4 w-4 text-amber-400 shrink-0 mt-0.5" />
          <div>
            <span className="text-xs font-bold text-white">Demonstration rules</span>
            <p className="mt-0.5 max-w-prose text-[11px] leading-relaxed text-purple-300/60">
              Wording invented for this demo. One click approves it, and the next review cites it.
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={!!busyId}
            onClick={() =>
              handleQuickAddJudgeRule(
                'FACT',
                'SOC 2 Type II Certification',
                'Nexus Technologies holds active SOC 2 Type II compliance verified by Ernst & Young.'
              )
            }
            className="text-[11px] h-7 px-2"
          >
            + Fact: SOC 2
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={!!busyId}
            onClick={() =>
              handleQuickAddJudgeRule(
                'PROHIBITED_TERM',
                'foolproof',
                'The term "foolproof" is prohibited in all external customer communications.'
              )
            }
            className="text-[11px] h-7 px-2 text-amber-300 border-amber-500/40"
          >
            + Banned Term: &quot;foolproof&quot;
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={!!busyId}
            onClick={() =>
              handleQuickAddJudgeRule(
                'POLICY',
                'Zero Downtime Claims',
                'Communications must never guarantee 100% or zero downtime without approved engineering SLA addendum.'
              )
            }
            className="text-[11px] h-7 px-2 text-amber-300 border-amber-500/40"
          >
            + Policy: Zero Downtime
          </Button>
        </div>
      </div>

      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as any)}>
        <TabsList className="w-full sm:w-auto grid grid-cols-3">
          <TabsTrigger value="ITEMS" className="gap-2">
            <Layers className="h-4 w-4" />
            Rules ({items.length})
          </TabsTrigger>
          <TabsTrigger value="SOURCES" className="gap-2">
            <FileText className="h-4 w-4" />
            Sources ({sources.length})
          </TabsTrigger>
          <TabsTrigger value="PROFILE" className="gap-2">
            <Palette className="h-4 w-4" />
            Brand Identity & Tone
          </TabsTrigger>
        </TabsList>

        {/* Tab 1: Knowledge Items */}
        <TabsContent value="ITEMS" className="space-y-4 pt-2">
          {/* Filters */}
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={filterType}
                onChange={(e) => setFilterType(e.target.value)}
                aria-label="Filter rules by type"
                className="rounded-lg border border-purple-800/60 bg-purple-950/60 px-2.5 py-1.5 text-xs text-white shadow-xs focus:border-amber-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
              >
                <option value="ALL" className="bg-ink-900">All types</option>
                {KNOWLEDGE_TYPES.map((code) => (
                  <option key={code} value={code} className="bg-ink-900">
                    {knowledgeTypeLabel(code)}
                  </option>
                ))}
              </select>

              <select
                value={filterStatus}
                onChange={(e) => setFilterStatus(e.target.value)}
                aria-label="Filter rules by status"
                className="rounded-lg border border-purple-800/60 bg-purple-950/60 px-2.5 py-1.5 text-xs text-white shadow-xs focus:border-amber-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
              >
                <option value="ALL" className="bg-ink-900">All statuses</option>
                <option value="APPROVED" className="bg-ink-900">Approved</option>
                <option value="PENDING" className="bg-ink-900">Pending</option>
                <option value="REJECTED" className="bg-ink-900">Rejected</option>
              </select>
            </div>

            <div className="relative w-full sm:w-64">
              <Search className="absolute left-3 top-2.5 h-3.5 w-3.5 text-purple-400/60" />
              <input
                type="text"
                placeholder="Search knowledge..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="w-full rounded-lg border border-purple-800/60 bg-purple-950/60 py-1.5 pl-8 pr-3 text-xs text-white placeholder-purple-400/40 shadow-xs focus:border-amber-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
              />
            </div>
          </div>

          {/* Items List */}
          {knowledge.isLoading && items.length === 0 ? (
            <div className="flex h-64 items-center justify-center">
              <LoadingSpinner size="lg" className="text-amber-400" />
            </div>
          ) : knowledge.error && items.length === 0 ? (
            <div className="space-y-3">
              <ErrorBlock
                error={knowledge.error}
                onRetry={knowledge.refetch}
                title="Knowledge rules could not be read"
              />
              <p className="text-[11px] leading-relaxed text-purple-300/70">
                This is a failed request, not an empty knowledge base.
              </p>
            </div>
          ) : filteredItems.length > 0 ? (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              {filteredItems.map((it) => {
                const statusBadge = knowledgeStatusBadge(it.status);

                return (
                  <Card key={it.id} className="flex flex-col justify-between hover:border-amber-500/40">
                    <CardHeader className="pb-2">
                      <div className="flex items-center justify-between">
                        <Badge variant="outline" title={it.type} className="font-mono text-[11px] text-amber-300 border-amber-500/40">
                          {knowledgeTypeLabel(it.type)}
                        </Badge>
                        <div className="flex items-center gap-2">
                          <span className="text-[11px] text-purple-400/70 font-mono">
                            v{it.current_version}
                          </span>
                          <Badge variant={statusBadge} title={it.status}>{humanLabel(it.status)}</Badge>
                        </div>
                      </div>
                      <CardTitle className="text-sm font-bold text-white mt-2">
                        {it.title}
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-2 py-2">
                      <p className="text-xs text-purple-200/90 leading-relaxed bg-purple-950/60 p-2.5 rounded-xl border border-purple-900/40">
                        {it.body}
                      </p>
                    </CardContent>
                    <CardFooter className="flex items-center justify-between border-t border-purple-900/30 pt-3 text-xs">
                      {it.status === 'PENDING' ? (
                        <div className="flex items-center gap-2 w-full justify-end">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => decideItem(it.id, false)}
                            disabled={!!busyId && busyId !== it.id}
                            className="h-7 text-xs text-red-400 border-red-500/40 hover:bg-red-500/10"
                          >
                            Reject
                          </Button>
                          <Button
                            size="sm"
                            onClick={() => decideItem(it.id, true)}
                            isLoading={busyId === it.id}
                            disabled={!!busyId && busyId !== it.id}
                            className="h-7 text-xs font-bold"
                            title="Approved rules become evidence every review is checked against"
                          >
                            Approve
                          </Button>
                        </div>
                      ) : (
                        <div className="flex items-center justify-between w-full">
                          <span className="text-[11px] text-purple-300/60">
                            {it.status === 'APPROVED' ? 'Reviews cite this rule' : 'Excluded from reviews'}
                          </span>
                          {it.status === 'APPROVED' && (
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => {
                                setVersionModal(it);
                                setNewVersionBody(it.body);
                                setChangeNote('');
                              }}
                              className="h-7 text-xs gap-1"
                            >
                              <History className="h-3 w-3 text-amber-400" />
                              New version
                            </Button>
                          )}
                        </div>
                      )}
                    </CardFooter>
                  </Card>
                );
              })}
            </div>
          ) : (
            <Card>
              <CardContent className="py-16 text-center text-xs text-purple-300/60">
                <BookOpen className="mx-auto h-8 w-8 text-purple-400/40 mb-2" />
                {items.length === 0 ? (
                  <>
                    <p className="text-sm font-semibold text-white">This workspace has no knowledge yet</p>
                    <p className="mt-1 mx-auto max-w-md leading-relaxed">
                      Reviews have nothing to check against until you add rules or import a page.
                    </p>
                  </>
                ) : (
                  <>
                    <p className="text-sm font-semibold text-white">No rule matches this view</p>
                    <p className="mt-1 mx-auto max-w-md leading-relaxed">
                      This workspace has {formatCount(items.length)} knowledge{' '}
                      {items.length === 1 ? 'rule' : 'rules'}; none matches{' '}
                      {[
                        filterType !== 'ALL' ? `type “${knowledgeTypeLabel(filterType)}”` : null,
                        filterStatus !== 'ALL' ? `status “${humanLabel(filterStatus)}”` : null,
                        search ? `“${search}”` : null,
                      ]
                        .filter(Boolean)
                        .join(', ')}
                      .
                    </p>
                  </>
                )}
                <div className="mt-4 flex items-center justify-center gap-2">
                  {(filterType !== 'ALL' || filterStatus !== 'ALL' || search) && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setFilterType('ALL');
                        setFilterStatus('ALL');
                        setSearch('');
                      }}
                    >
                      Clear filters
                    </Button>
                  )}
                  <Button size="sm" onClick={() => setCreateItemModal(true)} className="gap-1.5 font-bold">
                    <Plus className="h-4 w-4" /> Add rule
                  </Button>
                </div>
              </CardContent>
            </Card>
          )}
        </TabsContent>

        {/* Tab 2: Source Documents */}
        <TabsContent value="SOURCES" className="space-y-4 pt-2">
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-sm font-bold text-white flex items-center gap-2">
                <Globe className="h-4 w-4 text-amber-400" /> Import a web page
              </CardTitle>
              <CardDescription className="text-xs text-purple-200/70">
                Reads a public page and proposes rules for you to approve.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleImportUrl} className="flex gap-2">
                <Input
                  value={urlInput}
                  onChange={(e) => setUrlInput(e.target.value)}
                  placeholder="https://brand.example.com/guidelines"
                  aria-label="Public web page URL to import as a knowledge source"
                  required
                  className="flex-1"
                />
                <Button type="submit" size="sm" isLoading={urlImporting} className="font-bold">
                  Fetch &amp; Propose
                </Button>
              </form>
              <p className="mt-2 text-[11px] leading-relaxed text-purple-300/70">
                Fetched in the background. The source below updates itself, and private or internal
                addresses are refused.
              </p>
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-sm font-bold text-white">Source documents</CardTitle>
              <CardDescription className="text-xs text-purple-200/70">
                Documents already uploaded. Their extracted rules stay pending until approved.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {sources.length > 0 ? (
                <div className="divide-y divide-purple-900/30">
                  {sources.map((s) => (
                    <div key={s.id} className="flex items-start justify-between gap-3 py-3.5">
                      <div className="space-y-1 min-w-0">
                        <p className="text-xs font-bold text-white">{s.title}</p>
                        <div className="flex flex-wrap items-center gap-2 text-[11px] text-purple-300/60">
                          <span>{identifierLabel(s.kind)}</span>
                          <span>•</span>
                          <span title={absoluteTime(s.created_at)}>
                            added {relativeTime(s.created_at)}
                          </span>
                          {s.url && (
                            <>
                              <span>•</span>
                              <a
                                href={s.url}
                                target="_blank"
                                rel="noreferrer noopener"
                                className="max-w-[220px] truncate text-amber-300 underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
                              >
                                {s.url}
                              </a>
                            </>
                          )}
                        </div>
                        {s.status === 'QUEUED' && (
                          <div className="flex items-center gap-1.5 text-[11px] text-purple-200/80">
                            <LoadingSpinner size="sm" /> The worker has not read this page yet. This
                            list refreshes on its own while it is queued.
                          </div>
                        )}
                        {s.error && (
                          <p
                            role="status"
                            className="rounded-lg border border-red-500/30 bg-red-950/40 px-2.5 py-1.5 text-[11px] leading-relaxed text-red-200"
                          >
                            <strong className="font-bold">Why ingestion stopped:</strong> {s.error}
                          </p>
                        )}
                      </div>
                      <div className="flex shrink-0 items-center gap-3">
                        <Badge
                          variant={
                            s.status === 'APPROVED'
                              ? 'success'
                              : s.status === 'REJECTED' || s.status === 'FAILED'
                                ? 'destructive'
                                : s.status === 'QUEUED'
                                  ? 'secondary'
                                  : 'warning'
                          }
                          title={
                            s.status === 'QUEUED'
                              ? 'Waiting for the background worker to fetch and read it'
                              : s.status === 'FAILED'
                                ? 'The worker could not turn this into rules — the reason is shown above'
                                : undefined
                          }
                        >
                          {humanLabel(s.status)}
                        </Badge>
                        {s.status === 'PENDING' && (
                          <>
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => decideSource(s.id, false)}
                              disabled={!!busyId && busyId !== s.id}
                              className="text-xs"
                            >
                              Reject
                            </Button>
                            <Button
                              size="sm"
                              onClick={() => decideSource(s.id, true)}
                              isLoading={busyId === s.id}
                              disabled={!!busyId && busyId !== s.id}
                              className="font-bold text-xs"
                            >
                              Approve
                            </Button>
                          </>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              ) : knowledge.error ? (
                <ErrorBlock
                  error={knowledge.error}
                  onRetry={knowledge.refetch}
                  title="Source documents could not be read"
                />
              ) : (
                <p className="text-center text-xs text-purple-300/60 py-8">
                  No source documents uploaded yet. Upload a guideline PDF or import a published
                  brand page above — either way the rules it yields stay pending until you approve
                  them.
                </p>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* Tab 3: Brand Identity & Tone Profile */}
        <TabsContent value="PROFILE" className="space-y-4 pt-2">
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-sm font-bold text-white">Brand identity and tone</CardTitle>
              <CardDescription className="text-xs text-purple-200/70">
                Voice, tone and colour rules Agent 4 judges copy against.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {profileFailed && !profile ? (
                <div className="space-y-3">
                  <ErrorBlock
                    error={{ message: 'The saved brand profile did not arrive.' } as Error}
                    onRetry={knowledge.refetch}
                    title="Brand profile not loaded"
                  />
                  <p className="text-[11px] leading-relaxed text-purple-300/70">
                    The blank fields below are a failed load, not an empty profile. Do not save yet.
                  </p>
                </div>
              ) : (
              <form onSubmit={handleSaveProfile} className="space-y-4">
                {!profile && (
                  <Alert variant="info" title="No profile saved yet">
                    Save this form to create the profile tone checks run against.
                  </Alert>
                )}
                <div>
                  <label className="mb-1 block text-xs font-medium text-purple-200">
                    Brand Name *
                  </label>
                  <Input
                    value={brandName}
                    onChange={(e) => setBrandName(e.target.value)}
                    required
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-purple-200">
                    Brand Description & Purpose
                  </label>
                  <Textarea
                    value={brandDesc}
                    onChange={(e) => setBrandDesc(e.target.value)}
                    rows={2}
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-purple-200">
                    Voice & tone
                  </label>
                  <Textarea
                    value={brandTone}
                    onChange={(e) => setBrandTone(e.target.value)}
                    rows={4}
                    className="font-mono text-xs"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-purple-200">
                    Palette hex colors, comma-separated
                  </label>
                  <Input
                    value={brandColors}
                    onChange={(e) => setBrandColors(e.target.value)}
                    placeholder="#1E40AF, #0EA5E9, #10B981, #FFFFFF"
                  />
                </div>

                <Button type="submit" isLoading={profileSaving} className="font-bold shadow-gold-sm">
                  Save Brand Profile
                </Button>
              </form>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {/* Modal: Create Knowledge Item */}
      <Dialog
        open={createItemModal}
        onClose={() => setCreateItemModal(false)}
        title="New rule"
        description="New rules start as pending until an administrator approves them."
      >
        <form onSubmit={handleCreateItem} className="space-y-4 pt-2">
          <div>
            <label className="block text-xs font-medium text-purple-200 mb-1">
              Type
            </label>
            <select
              value={newItemType}
              onChange={(e) => setNewItemType(e.target.value as any)}
              className="w-full rounded-lg border border-purple-800/60 bg-purple-950/60 p-2 text-xs text-white focus:border-amber-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
            >
              {KNOWLEDGE_TYPES.map((code) => (
                <option key={code} value={code} className="bg-ink-900">
                  {knowledgeTypeLabel(code)}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-xs font-medium text-purple-200 mb-1">
              Title
            </label>
            <Input
              value={newItemTitle}
              onChange={(e) => setNewItemTitle(e.target.value)}
              placeholder="e.g. Q3 Customer Count or Competitor Comparison Policy"
              required
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-purple-200 mb-1">
              Rule Statement / Approved Evidence *
            </label>
            <Textarea
              value={newItemBody}
              onChange={(e) => setNewItemBody(e.target.value)}
              placeholder="Exact wording, numeric facts, or specific policy conditions..."
              rows={4}
              required
            />
          </div>

          <div className="flex justify-end gap-2 pt-3 border-t border-purple-900/30">
            <Button variant="outline" type="button" onClick={() => setCreateItemModal(false)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={itemSubmitting} className="font-bold shadow-gold-sm">
              Create Item
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Modal: Create Version (Triggers Change Impact!) */}
      <Dialog
        open={!!versionModal}
        onClose={() => setVersionModal(null)}
        title={`New version: ${versionModal?.title}`}
        description="Adds an immutable version. Reviews citing the old one are flagged in Change Impact."
      >
        <form onSubmit={handleCreateVersion} className="space-y-4 pt-2">
          <div>
            <label className="block text-xs font-medium text-purple-200 mb-1">
              Updated statement
            </label>
            <Textarea
              value={newVersionBody}
              onChange={(e) => setNewVersionBody(e.target.value)}
              rows={4}
              required
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-purple-200 mb-1">
              Change note
            </label>
            <Input
              value={changeNote}
              onChange={(e) => setChangeNote(e.target.value)}
              placeholder="e.g. Updated customer count to 6,000 for Q4 2024"
              required
            />
          </div>

          <div className="flex justify-end gap-2 pt-3 border-t border-purple-900/30">
            <Button variant="outline" type="button" onClick={() => setVersionModal(null)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={versionSubmitting} className="font-bold shadow-gold-sm">
              Commit Version & Propagate Impact
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Modal: Upload Source Document */}
      <Dialog
        open={uploadSourceModal}
        onClose={() => setUploadSourceModal(false)}
        title="Upload Brand Guideline Document"
        description="PDF, DOCX, PPTX, text/markdown or a marketing email (.eml). Extracted rules stay pending until you approve them."
      >
        <form onSubmit={handleUploadSource} className="space-y-4 pt-2">
          <div>
            <label className="block text-xs font-medium text-purple-200 mb-1">
              Title
            </label>
            <Input
              value={sourceTitle}
              onChange={(e) => setSourceTitle(e.target.value)}
              placeholder="e.g. Global Brand Guidelines 2024"
              required
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-purple-200 mb-1">
              File Attachment
            </label>
            <input
              type="file"
              accept=".pdf,.docx,.pptx,.txt,.md,.eml"
              onChange={(e) => setSourceFile(e.target.files?.[0] || null)}
              className="w-full text-xs text-purple-300 file:rounded-lg file:border-0 file:bg-purple-900/60 file:px-3 file:py-1.5 file:text-xs file:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
            />
            <p className="mt-1.5 text-[11px] leading-relaxed text-purple-300/70">
              Up to {maxUploadMb} MB.{' '}
              {capabilities.data && !capabilities.data.ocr
                ? 'This host has no OCR binary, so a scanned PDF or image-only deck yields no text to extract — export the document as PDF with a text layer, or paste the rule in directly.'
                : 'Text-layer documents are read directly; scanned pages go through OCR.'}
            </p>
          </div>

          <div className="flex justify-end gap-2 pt-3 border-t border-purple-900/30">
            <Button variant="outline" type="button" onClick={() => setUploadSourceModal(false)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={sourceSubmitting} className="font-bold shadow-gold-sm">
              Upload & Ingest
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}

/**
 * What semantic retrieval can actually see.
 *
 * An approved fact without a vector for the currently configured embedder is invisible to Agent 2,
 * so a review can pass a claim the brand already settled. The count is stated rather than hidden,
 * and embedding them is an explicit click — never something a page load spends provider calls on.
 */
function RetrievalCoverage() {
  const status = useResource(getIndexStatus);
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const flight = useInFlight();

  if (status.error && !status.data) {
    return (
      <Alert variant="warning" title="Semantic coverage unknown">
        {status.error.message} Rules are still matched by exact term.
      </Alert>
    );
  }
  const data = status.data;
  if (!data) return null;

  const run = async () => {
    if (!flight.begin('reindex')) return;
    setBusy(true);
    try {
      const result = await reindexKnowledge(50);
      if (result.failed) {
        toast(`${result.indexed} indexed, ${result.failed} failed: ${result.last_error}`, 'error');
      } else if (result.remaining) {
        toast(`${result.indexed} indexed. ${result.remaining} still to go — run it again.`, 'info');
      } else {
        toast('Every approved rule is indexed.', 'success');
      }
      status.refetch();
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Indexing failed.', 'error');
    } finally {
      flight.end('reindex');
      setBusy(false);
    }
  };

  const indexed = data.approved - data.unindexed;
  const missing = Math.min(data.unindexed, 50);

  return (
    <div
      className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-purple-800/40 bg-purple-950/30 px-3.5 py-2.5"
      title={`Vectors from ${data.provider} / ${data.model} (${data.dim}-dimensional)`}
    >
      <p className="text-[11px] leading-relaxed text-purple-200/80">
        Semantic search covers{' '}
        <strong className="tabular-nums text-white">
          {formatCount(indexed)} of {formatCount(data.approved)}
        </strong>{' '}
        approved rules.{' '}
        {data.unindexed === 0
          ? 'Ranking sees the whole knowledge base.'
          : `The rest are still found by exact term match, but not ranked by meaning.`}
      </p>
      {data.unindexed > 0 && (
        <Button variant="outline" size="sm" onClick={run} isLoading={busy} className="gap-1.5 text-[11px]">
          Index {missing} {data.unindexed === 1 ? 'rule' : 'rules'}
        </Button>
      )}
    </div>
  );
}
