"use client";

import type { AIConfiguration, ConfiguredAIProvider } from "@pourcast/api-client";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Field,
  Input,
  Select,
  Skeleton,
} from "@pourcast/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

type FormState = Omit<
  AIConfiguration,
  | "environment_provider"
  | "openai_api_key_configured"
  | "gemini_api_key_configured"
  | "vertex_auth_mode"
  | "custom_api_key_configured"
> & {
  openai_api_key: string;
  gemini_api_key: string;
  vertex_service_account_json: string;
  custom_api_key: string;
};

const EMPTY_FORM: FormState = {
  provider: "environment",
  openai_api_key: "",
  openai_base_url: "https://api.openai.com/v1",
  openai_text_model: "gpt-5.4",
  openai_image_model: "gpt-image-2",
  openai_image_quality: "medium",
  gemini_api_key: "",
  gemini_base_url: "https://generativelanguage.googleapis.com/v1beta",
  gemini_text_model: "gemini-2.5-flash",
  gemini_image_model: "gemini-2.5-flash-image",
  vertex_project: "",
  vertex_location: "us-central1",
  vertex_text_model: "gemini-2.5-flash",
  vertex_image_model: "gemini-2.5-flash-image",
  vertex_service_account_json: "",
  custom_api_key: "",
  custom_base_url: "",
  custom_text_model: "",
  custom_image_model: "",
  local_bottle_cutout_dir: "",
};

const PROVIDERS: Array<{ value: ConfiguredAIProvider; label: string }> = [
  { value: "openai", label: "OpenAI" },
  { value: "gemini", label: "Gemini API key" },
  { value: "vertex", label: "Google Vertex AI" },
  { value: "custom", label: "Other / OpenAI-compatible" },
  { value: "environment", label: "Server environment" },
];

export function AIConfigurationPanel() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [notice, setNotice] = useState<string | null>(null);

  const configuration = useQuery({
    queryKey: ["ai-configuration"],
    queryFn: ({ signal }) => api.getAIConfiguration(signal),
  });

  useEffect(() => {
    if (!configuration.data) return;
    const data = configuration.data;
    setForm({
      provider: data.provider,
      openai_api_key: "",
      openai_base_url: data.openai_base_url,
      openai_text_model: data.openai_text_model,
      openai_image_model: data.openai_image_model,
      openai_image_quality: data.openai_image_quality,
      gemini_api_key: "",
      gemini_base_url: data.gemini_base_url,
      gemini_text_model: data.gemini_text_model,
      gemini_image_model: data.gemini_image_model,
      vertex_project: data.vertex_project,
      vertex_location: data.vertex_location,
      vertex_text_model: data.vertex_text_model,
      vertex_image_model: data.vertex_image_model,
      vertex_service_account_json: "",
      custom_api_key: "",
      custom_base_url: data.custom_base_url,
      custom_text_model: data.custom_text_model,
      custom_image_model: data.custom_image_model,
      local_bottle_cutout_dir: data.local_bottle_cutout_dir,
    });
  }, [configuration.data]);

  const save = useMutation({
    mutationFn: () =>
      api.updateAIConfiguration({
        provider: form.provider,
        clear_openai_api_key: false,
        clear_gemini_api_key: false,
        clear_vertex_service_account: false,
        clear_custom_api_key: false,
        ...(form.openai_api_key ? { openai_api_key: form.openai_api_key } : {}),
        openai_base_url: form.openai_base_url,
        openai_text_model: form.openai_text_model,
        openai_image_model: form.openai_image_model,
        openai_image_quality: form.openai_image_quality,
        ...(form.gemini_api_key ? { gemini_api_key: form.gemini_api_key } : {}),
        gemini_base_url: form.gemini_base_url,
        gemini_text_model: form.gemini_text_model,
        gemini_image_model: form.gemini_image_model,
        vertex_project: form.vertex_project,
        vertex_location: form.vertex_location,
        vertex_text_model: form.vertex_text_model,
        vertex_image_model: form.vertex_image_model,
        ...(form.vertex_service_account_json
          ? { vertex_service_account_json: form.vertex_service_account_json }
          : {}),
        ...(form.custom_api_key ? { custom_api_key: form.custom_api_key } : {}),
        custom_base_url: form.custom_base_url,
        custom_text_model: form.custom_text_model,
        custom_image_model: form.custom_image_model,
        local_bottle_cutout_dir: form.local_bottle_cutout_dir,
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["ai-configuration"], data);
      setForm((current) => ({
        ...current,
        openai_api_key: "",
        gemini_api_key: "",
        vertex_service_account_json: "",
        custom_api_key: "",
      }));
      setNotice("AI configuration saved. New generation requests will use it immediately.");
    },
    onError: (error: Error) => setNotice(error.message),
  });

  const update = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((current) => ({ ...current, [key]: value }));

  if (configuration.isPending) return <Skeleton className="h-96 w-full" />;
  if (configuration.error)
    return <QueryError error={configuration.error} what="AI configuration" />;

  const status = configuration.data;

  return (
    <div className="grid gap-6">
      {notice ? <Alert tone="info">{notice}</Alert> : null}

      <Card>
        <CardHeader>
          <CardTitle>Active provider</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 md:grid-cols-2">
          <Field label="Provider">
            <Select
              value={form.provider}
              onChange={(event) => update("provider", event.target.value as ConfiguredAIProvider)}
            >
              {PROVIDERS.map((provider) => (
                <option key={provider.value} value={provider.value}>
                  {provider.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Bottle cutout directory">
            <Input
              value={form.local_bottle_cutout_dir}
              onChange={(event) => update("local_bottle_cutout_dir", event.target.value)}
              placeholder="C:\\path\\to\\cutout_images"
            />
          </Field>
          <ProviderExplanation
            provider={form.provider}
            environment={status?.environment_provider}
          />
        </CardContent>
      </Card>

      {form.provider === "openai" ? (
        <OpenAIFields form={form} status={status} update={update} />
      ) : null}
      {form.provider === "gemini" ? (
        <GeminiFields form={form} status={status} update={update} />
      ) : null}
      {form.provider === "vertex" ? (
        <VertexFields form={form} status={status} update={update} />
      ) : null}
      {form.provider === "custom" ? (
        <CustomFields form={form} status={status} update={update} />
      ) : null}

      <Alert tone="warning" title="Credential safety">
        Saved keys are envelope-encrypted by the API and are never returned to this page. Leave a
        key field blank to keep the stored value. Only organization administrators can access this
        configuration.
      </Alert>

      <div>
        <Button disabled={save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? "Saving..." : "Save AI configuration"}
        </Button>
      </div>
    </div>
  );
}

type Update = <K extends keyof FormState>(key: K, value: FormState[K]) => void;

function OpenAIFields({
  form,
  status,
  update,
}: {
  form: FormState;
  status?: AIConfiguration;
  update: Update;
}) {
  return (
    <ProviderCard title="OpenAI" configured={status?.openai_api_key_configured}>
      <SecretField
        label="OpenAI API key"
        value={form.openai_api_key}
        configured={status?.openai_api_key_configured}
        onChange={(value) => update("openai_api_key", value)}
      />
      <TextField
        label="Base URL"
        value={form.openai_base_url}
        onChange={(value) => update("openai_base_url", value)}
      />
      <TextField
        label="Text model"
        value={form.openai_text_model}
        onChange={(value) => update("openai_text_model", value)}
      />
      <TextField
        label="Image model"
        value={form.openai_image_model}
        onChange={(value) => update("openai_image_model", value)}
      />
      <Field label="Image quality">
        <Select
          value={form.openai_image_quality}
          onChange={(event) => update("openai_image_quality", event.target.value)}
        >
          <option value="low">Low</option>
          <option value="medium">Medium</option>
          <option value="high">High</option>
        </Select>
      </Field>
    </ProviderCard>
  );
}

function GeminiFields({
  form,
  status,
  update,
}: {
  form: FormState;
  status?: AIConfiguration;
  update: Update;
}) {
  return (
    <ProviderCard title="Gemini API" configured={status?.gemini_api_key_configured}>
      <SecretField
        label="Gemini API key"
        value={form.gemini_api_key}
        configured={status?.gemini_api_key_configured}
        onChange={(value) => update("gemini_api_key", value)}
      />
      <TextField
        label="Base URL"
        value={form.gemini_base_url}
        onChange={(value) => update("gemini_base_url", value)}
      />
      <TextField
        label="Text model"
        value={form.gemini_text_model}
        onChange={(value) => update("gemini_text_model", value)}
      />
      <TextField
        label="Image model"
        value={form.gemini_image_model}
        onChange={(value) => update("gemini_image_model", value)}
      />
    </ProviderCard>
  );
}

function VertexFields({
  form,
  status,
  update,
}: {
  form: FormState;
  status?: AIConfiguration;
  update: Update;
}) {
  return (
    <ProviderCard
      title="Google Vertex AI"
      configured={status?.vertex_auth_mode !== "not_configured"}
    >
      <TextField
        label="GCP project id"
        value={form.vertex_project}
        onChange={(value) => update("vertex_project", value)}
      />
      <TextField
        label="Location"
        value={form.vertex_location}
        onChange={(value) => update("vertex_location", value)}
      />
      <TextField
        label="Text model"
        value={form.vertex_text_model}
        onChange={(value) => update("vertex_text_model", value)}
      />
      <TextField
        label="Image model"
        value={form.vertex_image_model}
        onChange={(value) => update("vertex_image_model", value)}
      />
      <Field label="Service-account JSON (optional)" className="md:col-span-2">
        <textarea
          className="min-h-36 w-full rounded-md border border-slate-300 bg-white px-3 py-2 font-mono text-xs text-slate-900 shadow-sm dark:border-slate-700 dark:bg-slate-950 dark:text-slate-100"
          value={form.vertex_service_account_json}
          onChange={(event) => update("vertex_service_account_json", event.target.value)}
          placeholder={
            status?.vertex_auth_mode === "service_account"
              ? "Stored securely - paste to replace"
              : "Leave blank to use Application Default Credentials"
          }
        />
      </Field>
    </ProviderCard>
  );
}

function CustomFields({
  form,
  status,
  update,
}: {
  form: FormState;
  status?: AIConfiguration;
  update: Update;
}) {
  return (
    <ProviderCard title="Other / OpenAI-compatible" configured={status?.custom_api_key_configured}>
      <SecretField
        label="API key"
        value={form.custom_api_key}
        configured={status?.custom_api_key_configured}
        onChange={(value) => update("custom_api_key", value)}
      />
      <TextField
        label="Base URL"
        value={form.custom_base_url}
        onChange={(value) => update("custom_base_url", value)}
      />
      <TextField
        label="Text model"
        value={form.custom_text_model}
        onChange={(value) => update("custom_text_model", value)}
      />
      <TextField
        label="Image model"
        value={form.custom_image_model}
        onChange={(value) => update("custom_image_model", value)}
      />
    </ProviderCard>
  );
}

function ProviderCard({
  title,
  configured,
  children,
}: {
  title: string;
  configured?: boolean;
  children: React.ReactNode;
}) {
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between">
        <CardTitle>{title}</CardTitle>
        <Badge tone={configured ? "success" : "warning"}>
          {configured ? "credentials configured" : "credentials required"}
        </Badge>
      </CardHeader>
      <CardContent className="grid gap-4 md:grid-cols-2">{children}</CardContent>
    </Card>
  );
}

function SecretField({
  label,
  value,
  configured,
  onChange,
}: {
  label: string;
  value: string;
  configured?: boolean;
  onChange: (value: string) => void;
}) {
  return (
    <Field label={label}>
      <Input
        type="password"
        autoComplete="new-password"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={configured ? "Stored securely - enter to replace" : "Required"}
      />
    </Field>
  );
}

function TextField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Field label={label}>
      <Input value={value} onChange={(event) => onChange(event.target.value)} />
    </Field>
  );
}

function ProviderExplanation({
  provider,
  environment,
}: {
  provider: ConfiguredAIProvider;
  environment?: string;
}) {
  const descriptions: Record<ConfiguredAIProvider, string> = {
    openai: "Uses the OpenAI Responses and Images APIs for both copy and directed artwork.",
    gemini: "Uses a Google AI Studio Gemini API key for both copy and Gemini image editing.",
    vertex:
      "Uses Vertex AI with the configured project and either server ADC or the encrypted service account.",
    custom: "Uses an endpoint that implements the OpenAI Responses and Images API shapes.",
    environment: `Uses the API server environment configuration (${environment ?? "auto"}).`,
  };
  return <p className="self-end text-sm text-slate-500 md:col-span-2">{descriptions[provider]}</p>;
}
