"use client";

import { queryKeys, type PostType } from "@pourcast/api-client";
import {
  Alert,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Field,
  Input,
  Select,
  Skeleton,
  Table,
  TableWrap,
  Tbody,
  Td,
  Th,
  Thead,
} from "@pourcast/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

const CATEGORIES = ["", "wine", "whiskey", "tequila", "vodka", "beer", "rum", "gin"];
const POST_TYPES: readonly (readonly [PostType | "", string])[] = [
  ["", "Auto format"],
  ["single_image", "Single image"],
  ["carousel", "Carousel"],
  ["video", "Video"],
  ["reel", "Reel"],
  ["story", "Story"],
] as const;

export function CampaignPrompt() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [promptText, setPromptText] = useState("");
  const [postCount, setPostCount] = useState(3);
  const [focusCategory, setFocusCategory] = useState("");
  const [postType, setPostType] = useState<PostType | "">("");
  const [notice, setNotice] = useState<string | null>(null);

  const campaigns = useQuery({
    queryKey: queryKeys.campaigns,
    queryFn: ({ signal }) => api.listCampaigns(signal),
  });

  const create = useMutation({
    mutationFn: () =>
      api.promptCampaign({
        name,
        prompt_text: promptText,
        post_count: postCount,
        focus_category: focusCategory || undefined,
        post_type: postType || undefined,
      }),
    onSuccess: (result) => {
      const failures = result.failures ?? [];
      setNotice(
        `Created ${result.created} of ${result.requested} drafts. They are waiting in the approval queue.` +
          (failures.length ? ` Issues: ${failures.join("; ")}` : ""),
      );
      setName("");
      setPromptText("");
      setPostType("");
      void queryClient.invalidateQueries({ queryKey: queryKeys.campaigns });
      void queryClient.invalidateQueries({ queryKey: ["post-drafts"] });
    },
    onError: (error: Error) => setNotice(error.message),
  });

  const ready = name.trim().length > 0 && promptText.trim().length > 0;

  return (
    <div className="grid gap-6">
      {notice ? <Alert tone="info">{notice}</Alert> : null}

      <Card>
        <CardHeader>
          <CardTitle>Describe the campaign</CardTitle>
          <CardDescription>
            Every generated post lands in the approval queue unapproved and compliance-unchecked. A
            free-text brief buys convenience, not a shortcut past the gate.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4">
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Campaign name" className="sm:col-span-2">
              <Input
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="Super Bowl weekend bourbon series"
              />
            </Field>
            <Field label="Posts">
              <Input
                type="number"
                min={1}
                max={10}
                value={postCount}
                onChange={(event) => setPostCount(Number(event.target.value))}
              />
            </Field>
          </div>

          <Field label="Brief">
            <textarea
              value={promptText}
              onChange={(event) => setPromptText(event.target.value)}
              rows={4}
              placeholder="A five-post series for Super Bowl weekend featuring bourbon. Focus on game-day pairings and keep it warm rather than salesy."
              className="block w-full rounded-md border-0 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm ring-1 ring-inset ring-slate-300 focus:ring-2 focus:ring-inset focus:ring-amber-600 dark:bg-slate-900 dark:text-slate-100 dark:ring-slate-700"
            />
          </Field>

          <Field label="Bias toward a category" className="w-56">
            <Select
              value={focusCategory}
              onChange={(event) => setFocusCategory(event.target.value)}
            >
              {CATEGORIES.map((value) => (
                <option key={value || "any"} value={value}>
                  {value || "Any category"}
                </option>
              ))}
            </Select>
          </Field>

          <Field label="Format override" className="w-56">
            <Select
              value={postType}
              onChange={(event) => setPostType(event.target.value as PostType | "")}
            >
              {POST_TYPES.map(([value, label]) => (
                <option key={value || "auto"} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          </Field>

          <div>
            <Button onClick={() => create.mutate()} disabled={!ready || create.isPending}>
              {create.isPending ? "Drafting…" : "Draft the campaign"}
            </Button>
          </div>
        </CardContent>
      </Card>

      <div>
        <h2 className="mb-3 text-sm font-semibold text-slate-900 dark:text-slate-100">Campaigns</h2>
        {campaigns.error ? <QueryError error={campaigns.error} what="campaigns" /> : null}
        {campaigns.isPending ? (
          <Skeleton className="h-40 w-full" />
        ) : campaigns.data && campaigns.data.items.length > 0 ? (
          <TableWrap>
            <Table>
              <Thead>
                <tr>
                  <Th>Name</Th>
                  <Th>Origin</Th>
                  <Th>Window</Th>
                  <Th>Status</Th>
                </tr>
              </Thead>
              <Tbody>
                {campaigns.data.items.map((campaign) => (
                  <tr key={campaign.id}>
                    <Td className="font-medium">{campaign.name}</Td>
                    <Td className="capitalize">{campaign.origin.replace("_", " ")}</Td>
                    <Td className="whitespace-nowrap text-slate-500">
                      {campaign.starts_on} → {campaign.ends_on}
                    </Td>
                    <Td className="capitalize">{campaign.status}</Td>
                  </tr>
                ))}
              </Tbody>
            </Table>
          </TableWrap>
        ) : (
          <TableWrap>
            <EmptyState title="No campaigns yet" hint="Describe one above." />
          </TableWrap>
        )}
      </div>
    </div>
  );
}
