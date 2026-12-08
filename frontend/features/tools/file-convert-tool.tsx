"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { ErrorState } from "@/components/error-state";
import { Dropzone } from "@/features/ingest/dropzone";
import { ingestApi } from "@/features/ingest/api";
import { JobList } from "@/features/ingest/job-list";
import { PreviewSheet } from "@/features/ingest/preview-sheet";

/** Document conversion (the old Converter page's Documents section): drop files, watch the job, preview the Markdown. */
export function FileConvertTool() {
  const [jobId, setJobId] = useState<string | null>(null);
  const [previewFileId, setPreviewFileId] = useState<string | null>(null);

  const createJob = useMutation({
    mutationFn: ingestApi.createJob,
    onSuccess: (job) => setJobId(job.id),
    onError: (err) => toast.error(err instanceof Error ? err.message : "Upload failed"),
  });

  const jobQuery = useQuery({
    queryKey: ["ingest", "job", jobId],
    queryFn: () => ingestApi.getJob(jobId as string),
    enabled: Boolean(jobId),
    refetchInterval: (query) => (query.state.data?.status === "processing" ? 800 : false),
  });

  return (
    <div className="flex flex-col gap-4">
      <Dropzone onFiles={(files) => createJob.mutate(files)} disabled={createJob.isPending} />
      {createJob.isPending ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          Uploading…
        </p>
      ) : null}
      {jobQuery.isError ? (
        <ErrorState description="Couldn't check on your conversion job." onRetry={() => jobQuery.refetch()} />
      ) : jobQuery.data ? (
        <JobList job={jobQuery.data} onPreview={setPreviewFileId} />
      ) : null}
      <PreviewSheet jobId={jobId} fileId={previewFileId} onClose={() => setPreviewFileId(null)} />
    </div>
  );
}
