'use client';

export const dynamic = 'force-dynamic';

import React, { useMemo, useRef, useState } from 'react';
import { useInFlight } from '@/lib/useInFlight';
import { useRouter } from 'next/navigation';
import { createReview, getCapabilities, uploadFile } from '@/lib/api';
import { useResource } from '@/lib/useResource';
import type { Capabilities, InputType } from '@/lib/types';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Alert } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { riskBadge } from '@/lib/colors';
import {
  FileText,
  Image as ImageIcon,
  FileSpreadsheet,
  Mail,
  Video,
  Mic,
  Upload,
  FlaskConical,
  ArrowRight,
} from 'lucide-react';

/** Shown while the capabilities request is still out. Media stays closed until it is confirmed
 *  available: offering a tab on the assumption that the host can run it is the promise we are
 *  trying not to make. */
const UNKNOWN_CAPABILITIES: Capabilities = {
  ffmpeg: false,
  whisper: false,
  ocr: false,
  ai_live: true,
  ai_requests_used: 0,
  ai_requests_remaining: 0,
  ai_output_tokens_used: 0,
  ai_output_tokens_remaining: 0,
  max_requests_per_review: 0,
  max_output_tokens_per_review: 0,
  embedding_provider: 'dev',
  embedding_model: 'dev-hash',
  unindexed_knowledge: 0,
  max_upload_mb: 25,
  input_types: [],
  media_alternative: '',
};

const MODALITIES: { type: InputType; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { type: 'TEXT', label: 'Text', icon: FileText },
  { type: 'IMAGE', label: 'Image', icon: ImageIcon },
  { type: 'DOCUMENT', label: 'Document', icon: FileSpreadsheet },
  { type: 'EMAIL', label: 'Email (.eml)', icon: Mail },
  { type: 'VIDEO', label: 'Video', icon: Video },
  { type: 'AUDIO', label: 'Audio', icon: Mic },
];

const CHANNELS = [
  { value: 'email', label: 'Email' },
  { value: 'social', label: 'Social' },
  { value: 'website', label: 'Website' },
  { value: 'advertisement', label: 'Paid ad' },
  { value: 'press_release', label: 'Press release' },
  { value: 'sales_collateral', label: 'Sales collateral' },
];

// The API takes these as free-text identifiers, and they are read back into the model prompt.
// Choosing from a list keeps the reviewer out of the enum while preserving the exact value on the wire.
const CONTENT_TYPES = [
  { value: 'marketing_email', label: 'Marketing email' },
  { value: 'press_release', label: 'Press release' },
  { value: 'landing_page', label: 'Landing page' },
  { value: 'social_post', label: 'Social post' },
  { value: 'paid_ad', label: 'Paid ad' },
  { value: 'sales_collateral', label: 'Sales collateral' },
];

const AUDIENCES = [
  { value: 'enterprise_cto', label: 'Enterprise CTO' },
  { value: 'market_analysts', label: 'Market analysts' },
  { value: 'general_consumer', label: 'General consumer' },
  { value: 'developer', label: 'Developers' },
  { value: 'investor', label: 'Investors' },
];

const PRESETS: { key: 'critical' | 'contradiction' | 'compliant'; label: string; risk: string; badge: string; note: string }[] = [
  { key: 'critical', label: 'Competitor + guarantee', risk: 'CRITICAL', badge: 'critical', note: 'Names Salesforce and uses the banned term.' },
  { key: 'contradiction', label: 'Contradicted metrics', risk: 'HIGH', badge: 'high risk', note: 'Claims figures the approved facts deny.' },
  { key: 'compliant', label: 'Compliant copy', risk: 'LOW', badge: 'low risk', note: 'Approved terms, numbers and tone.' },
];

const FIELD_LABEL = 'text-xs font-medium text-white/70';

export default function NewReviewPage() {
  const router = useRouter();

  // Submission Form State
  const [inputType, setInputType] = useState<InputType>('TEXT');
  const [title, setTitle] = useState('');
  const [rawText, setRawText] = useState('');
  const [selectedFile, setSelectedFile] = useState<File | null>(null);

  // Metadata
  const [channel, setChannel] = useState('email');
  const [contentType, setContentType] = useState('marketing_email');
  const [audience, setAudience] = useState('enterprise_cto');
  const [campaign, setCampaign] = useState('Q4-Enterprise-Growth');
  const [context, setContext] = useState('');

  const [loading, setLoading] = useState(false);
  // A second submit is a second review of the same content, and the upload in front of it is paid
  // for twice. `loading` is React state, so two clicks in the same tick both read it as false;
  // this flips synchronously instead.
  const flight = useInFlight();
  const [error, setError] = useState<string | null>(null);

  const capabilities = useResource(getCapabilities);
  const caps = capabilities.data ?? UNKNOWN_CAPABILITIES;
  const modalityState = useMemo(() => {
    const byType = new Map(caps.input_types.map((entry) => [entry.type, entry]));
    return new Map<InputType, { enabled: boolean; reason: string }>(
      MODALITIES.map(({ type }) => {
        const entry = byType.get(type);
        // TEXT/IMAGE/DOCUMENT/EMAIL are pure Python and always run; anything the backend did not
        // list is treated as unavailable rather than guessed at.
        if (entry) return [type, { enabled: entry.enabled, reason: entry.reason }];
        return [type, type === 'TEXT' || type === 'IMAGE' || type === 'DOCUMENT' || type === 'EMAIL'
          ? { enabled: true, reason: '' }
          : { enabled: false, reason: 'Host has not reported support for this format.' }];
      })
    );
  }, [caps]);
  const maxMb = caps.max_upload_mb || 25;
  const mediaDisabled = !modalityState.get('VIDEO')!.enabled || !modalityState.get('AUDIO')!.enabled;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!title.trim()) {
      setError('Please provide a title for this content review.');
      return;
    }

    if (inputType === 'TEXT' && !rawText.trim()) {
      setError('Please enter or paste the content copy to evaluate.');
      return;
    }

    if (inputType !== 'TEXT' && !selectedFile) {
      setError(`Please upload a ${inputType.toLowerCase()} file.`);
      return;
    }

    if (selectedFile && selectedFile.size > maxMb * 1024 * 1024) {
      setError(`That file is ${(selectedFile.size / 1024 / 1024).toFixed(1)} MB and this deployment accepts at most ${maxMb} MB.`);
      return;
    }

    if (!flight.begin('submit')) return;
    setLoading(true);

    try {
      let fileId: string | undefined = undefined;

      // A file is only attached to the modality it was chosen for. The tab handler clears it when
      // the reviewer switches to Direct Text, and this is the other half of that promise: a review
      // whose input_type says TEXT must not carry a PDF nobody meant to submit.
      if (inputType !== 'TEXT' && selectedFile) {
        const uploaded = await uploadFile(selectedFile, 'content');
        fileId = uploaded.id;
      }

      const review = await createReview({
        title,
        input_type: inputType,
        raw_text: rawText,
        file_id: fileId,
        channel,
        content_type: contentType,
        audience,
        campaign,
        context,
      });

      router.push(`/reviews/${review.id}`);
    } catch (err: any) {
      setError(err.message || 'Failed to submit content for review.');
      setLoading(false);
      // Released only on the way out: a submitted review navigates away, and a screen still holding
      // the key after an error would refuse the retry the message just asked for.
      flight.end('submit');
    }
  };

  // Demo presets
  const loadPreset = (preset: 'critical' | 'contradiction' | 'compliant') => {
    setInputType('TEXT');
    if (preset === 'critical') {
      setTitle('Q4 Cloud Analytics Email Campaign');
      setChannel('email');
      setContentType('marketing_email');
      setAudience('enterprise_cto');
      setCampaign('Q4-Accelerate');
      setRawText(
        'Transform your enterprise with Nexus Analytics — the guaranteed #1 analytics solution. ' +
        'Our platform processes 10 million data points per second, 50% faster than Salesforce Analytics. ' +
        'Get guaranteed ROI in 90 days or your money back! Join 5,000+ customers in 40 countries who trust Nexus Technologies. ' +
        'Start your free trial today.'
      );
    } else if (preset === 'contradiction') {
      setTitle('Press Release - Enterprise Throughput Milestone');
      setChannel('press_release');
      setContentType('press_release');
      setAudience('market_analysts');
      setCampaign('Q4-Throughput');
      setRawText(
        'Nexus Analytics announces industry-first breakthrough processing 25 million data points per second. ' +
        'Offering foolproof analytics across 8,000 enterprise customers, Nexus continues to dominate mid-market analytics.'
      );
    } else {
      setTitle('Official Nexus Analytics Product Overview');
      setChannel('website');
      setContentType('landing_page');
      setAudience('enterprise_cto');
      setCampaign('Core-Product-2024');
      setRawText(
        'Founded in 2019, Nexus Technologies powers enterprise data teams with Nexus Analytics. ' +
        'Our high-performance engine processes 10M data points per second with rigorous SOC 2 Type II compliance. ' +
        'Trusted by 5,000 enterprise customers across 40 countries.'
      );
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-5">
      <h1 className="border-b border-white/10 pb-3 text-xl font-bold tracking-tight text-white">
        Submit content
      </h1>

      {error && <Alert variant="destructive">{error}</Alert>}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <div className="space-y-4">
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="flex items-center gap-1.5 text-sm font-bold text-white">
                <FlaskConical className="h-4 w-4 text-sakura-400" /> Demo presets
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-2">
              {PRESETS.map((preset) => (
                <button
                  key={preset.key}
                  type="button"
                  onClick={() => loadPreset(preset.key)}
                  aria-label={`Load the ${preset.label} scenario into the form`}
                  className="w-full rounded-lg border border-white/10 bg-white/[0.03] p-2.5 text-left transition-colors hover:border-sakura-500/40 hover:bg-white/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
                >
                  <div className="mb-1 flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-white">{preset.label}</span>
                    <Badge variant={riskBadge(preset.risk)} className="text-[11px]">
                      {preset.badge}
                    </Badge>
                  </div>
                  <p className="text-[11px] text-white/50">{preset.note}</p>
                </button>
              ))}
            </CardContent>
          </Card>
        </div>

        <div className="lg:col-span-2">
          <form onSubmit={handleSubmit} className="space-y-4">
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-sm font-bold text-white">Content</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <Input
                  label="Title"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="e.g. Q4 Global Product Announcement"
                  aria-required="true"
                />

                <Tabs
                  value={inputType}
                  onValueChange={(val) => {
                    setInputType(val as InputType);
                    setSelectedFile(null);
                  }}
                >
                  <TabsList className="grid w-full grid-cols-6">
                    {MODALITIES.map(({ type, label, icon: Icon }) => {
                      const state = modalityState.get(type)!;
                      return (
                        <TabsTrigger
                          key={type}
                          value={type}
                          className="gap-1.5 px-1"
                          disabled={!state.enabled}
                          reason={state.reason}
                        >
                          <Icon className="h-4 w-4" />
                          <span className="hidden md:inline">{label}</span>
                          <span className="md:hidden">{label.split(' ')[0]}</span>
                        </TabsTrigger>
                      );
                    })}
                  </TabsList>

                  {mediaDisabled && (
                    <p className="mt-3 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-2 text-[11px] text-white/60">
                      Video and audio are off on this host —{' '}
                      {modalityState.get('VIDEO')!.reason || modalityState.get('AUDIO')!.reason}{' '}
                      {caps.media_alternative || 'Upload the .eml export, or paste the script in Text.'}
                    </p>
                  )}
                  {/* An enabled modality can still be limited here. Saying so before the submission
                      beats a review whose warnings only appear afterwards. */}
                  {!mediaDisabled && modalityState.get(inputType)?.enabled && modalityState.get(inputType)?.reason && (
                    <p className="mt-3 rounded-lg border border-warn-500/25 bg-warn-950/20 px-3 py-2 text-[11px] text-warn-100">
                      {modalityState.get(inputType)!.reason}
                    </p>
                  )}
                  {capabilities.isLoading && (
                    <p className="mt-3 text-[11px] text-white/40">Checking supported formats…</p>
                  )}
                  {capabilities.error && !capabilities.isLoading && (
                    <p className="mt-3 text-[11px] text-warn-200">
                      Capabilities not confirmed — unsupported tabs stay closed.{' '}
                      <button
                        type="button"
                        aria-label="Retry the capabilities check"
                        onClick={capabilities.refetch}
                        className="font-semibold underline"
                      >
                        Retry
                      </button>
                    </p>
                  )}

                  <TabsContent value="TEXT" className="space-y-2">
                    <Textarea
                      label="Content copy"
                      value={rawText}
                      onChange={(e) => setRawText(e.target.value)}
                      placeholder="Paste the copy to review."
                      rows={8}
                      className="font-mono text-xs leading-relaxed"
                      hint="Claims are checked against approved facts."
                    />
                  </TabsContent>

                  <TabsContent value="IMAGE" className="space-y-2">
                    <p className={FIELD_LABEL}>Image *</p>
                    <FileDrop
                      accept="image/png,image/jpeg,image/webp"
                      placeholder="Click or drag an image here"
                      hint={`PNG, JPG, WEBP · ${maxMb} MB max`}
                      file={selectedFile}
                      maxMb={maxMb}
                      onFile={setSelectedFile}
                    />
                    <p className="text-[11px] text-white/50">Colors, logo, readability and text in the image are assessed.</p>
                    {!caps.ocr && (
                      <p className="text-[11px] text-warn-200">
                        No OCR engine here — text burned into the image is not read.
                      </p>
                    )}
                  </TabsContent>

                  <TabsContent value="DOCUMENT" className="space-y-2">
                    <p className={FIELD_LABEL}>Document *</p>
                    <FileDrop
                      accept=".pdf,.docx,.pptx,.txt,.md,.csv,.tsv,.xlsx"
                      placeholder="Click or drag a document here"
                      hint={`PDF, DOCX, PPTX, XLSX, CSV, TXT, MD · ${maxMb} MB max`}
                      file={selectedFile}
                      maxMb={maxMb}
                      onFile={setSelectedFile}
                    />
                    <p className="text-[11px] text-white/50">Findings cite the sheet cell, page, or slide.</p>
                  </TabsContent>

                  {/* Marketing email export — the multimodal source that works everywhere */}
                  <TabsContent value="EMAIL" className="space-y-2">
                    <p className={FIELD_LABEL}>Campaign email export (.eml) *</p>
                    <FileDrop
                      accept=".eml,message/rfc822"
                      placeholder="Click or drag the .eml here"
                      hint={`${maxMb} MB max · Or open it and paste the body in Text.`}
                      file={selectedFile}
                      maxMb={maxMb}
                      onFile={setSelectedFile}
                    />
                    <p className="text-[11px] text-white/50">
                      Headers, text and HTML read separately; findings cite the line.
                    </p>
                  </TabsContent>

                  <TabsContent value="VIDEO" className="space-y-2">
                    <p className={FIELD_LABEL}>Video *</p>
                    <FileDrop
                      accept="video/mp4,video/webm"
                      placeholder="Click or drag a video here"
                      hint={`MP4, WEBM · ${maxMb} MB max · first 2 minutes`}
                      file={selectedFile}
                      maxMb={maxMb}
                      onFile={setSelectedFile}
                    />
                    <p className="text-[11px] text-white/50">Transcribed with timestamps; frames sampled and described.</p>
                  </TabsContent>

                  <TabsContent value="AUDIO" className="space-y-2">
                    <p className={FIELD_LABEL}>Audio *</p>
                    <FileDrop
                      accept="audio/mpeg,audio/wav,audio/mp4,.mp3,.wav,.m4a"
                      placeholder="Click or drag an audio file here"
                      hint={`MP3, WAV, M4A · ${maxMb} MB max`}
                      file={selectedFile}
                      maxMb={maxMb}
                      onFile={setSelectedFile}
                    />
                    <p className="text-[11px] text-white/50">Transcribed with timestamps; findings cite the segment.</p>
                  </TabsContent>
                </Tabs>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-sm font-bold text-white">Context</CardTitle>
              </CardHeader>
              <CardContent className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Select label="Channel" value={channel} onChange={(e) => setChannel(e.target.value)} options={CHANNELS} />
                <Select
                  label="Content type"
                  value={contentType}
                  onChange={(e) => setContentType(e.target.value)}
                  options={CONTENT_TYPES}
                />
                <Select
                  label="Audience"
                  value={audience}
                  onChange={(e) => setAudience(e.target.value)}
                  options={AUDIENCES}
                />
                <Input
                  label="Campaign"
                  value={campaign}
                  onChange={(e) => setCampaign(e.target.value)}
                  placeholder="Q4-Growth-2024"
                />
                <div className="sm:col-span-2">
                  <Textarea
                    label="Instructions (optional)"
                    value={context}
                    onChange={(e) => setContext(e.target.value)}
                    placeholder="Disclaimers, regional rules, messaging nuances."
                    rows={2}
                  />
                </div>
              </CardContent>
              <CardFooter className="justify-end border-t border-white/10 pt-4">
                <Button type="submit" size="default" isLoading={loading} className="gap-2">
                  Submit for review
                  <ArrowRight className="h-4 w-4" />
                </Button>
              </CardFooter>
            </Card>
          </form>
        </div>
      </div>
    </div>
  );
}

/**
 * The picker the label promises: click it, keyboard-activate it, or drop a file onto it.
 *
 * These zones said "Click or drag … here" while only the native input answered a click, so a
 * reviewer who dragged got nothing at all — no error, and the file simply was not there at submit.
 * Over-size is refused here rather than at submit, because the reviewer keeps the file and the
 * reason names the limit instead of the transport.
 */
function FileDrop({
  accept,
  placeholder,
  hint,
  file,
  maxMb,
  onFile,
}: {
  accept: string;
  placeholder: string;
  hint: string;
  file: File | null;
  maxMb: number;
  onFile: (file: File | null) => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [isOver, setIsOver] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);

  const choose = (next: File | null) => {
    setRefused(null);
    if (next && next.size > maxMb * 1024 * 1024) {
      setRefused(
        `${next.name} is ${(next.size / 1024 / 1024).toFixed(1)} MB — the limit here is ${maxMb} MB, so it was not attached.`
      );
      return;
    }
    onFile(next);
  };

  return (
    <div>
      <div
        role="button"
        tabIndex={0}
        aria-label={`${placeholder}. ${hint}`}
        onClick={() => inputRef.current?.click()}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            inputRef.current?.click();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setIsOver(true);
        }}
        onDragLeave={() => setIsOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setIsOver(false);
          choose(e.dataTransfer.files?.[0] ?? null);
        }}
        className={[
          'flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed p-6 text-center transition',
          'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400',
          isOver
            ? 'border-sakura-400 bg-white/[0.06]'
            : 'border-white/15 bg-white/[0.02] hover:border-sakura-500/60',
        ].join(' ')}
      >
        <Upload className="mb-1.5 h-6 w-6 text-sakura-400/70" />
        <p className="max-w-full break-all text-xs font-medium text-white">
          {file ? file.name : placeholder}
        </p>
        <p className="mt-1 text-[11px] text-white/45">{hint}</p>
        {file && (
          <button
            type="button"
            aria-label={`Remove ${file.name} from this submission`}
            onClick={(e) => {
              e.stopPropagation();
              choose(null);
            }}
            className="mt-2 rounded text-[11px] text-sakura-300 underline underline-offset-2 hover:text-sakura-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
          >
            Remove
          </button>
        )}
      </div>
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        tabIndex={-1}
        aria-hidden="true"
        onChange={(e) => {
          choose(e.target.files?.[0] ?? null);
          // Reset so choosing the same path twice — after a refusal or a Remove — still fires.
          e.currentTarget.value = '';
        }}
        className="sr-only"
      />
      {refused && (
        <p role="alert" className="mt-1.5 text-[11px] text-red-300">
          {refused}
        </p>
      )}
    </div>
  );
}
