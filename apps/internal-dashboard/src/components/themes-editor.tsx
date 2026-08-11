"use client";

import type {
  EngagementType,
  PostType,
  ProductCategory,
  Theme,
  ThemeUpdate,
} from "@pourcast/api-client";
import { queryKeys, WEEKDAY_NAMES } from "@pourcast/api-client";
import {
  Alert,
  Button,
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

const CATEGORIES = [
  "wine",
  "whiskey",
  "brandy",
  "tequila",
  "mezcal",
  "vodka",
  "beer",
  "cider",
  "rum",
  "gin",
  "liqueur",
  "sake_and_soju",
  "ready_to_drink",
  "vermouth",
  "moonshine",
];
const POST_TYPES = ["single_image", "carousel", "reel", "video", "story"];
const ENGAGEMENT_TYPES = ["none", "caption_poll", "guess_price", "choose_this", "quiz"];

export function ThemesEditor() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [saved, setSaved] = useState<string | null>(null);

  const themes = useQuery({
    queryKey: queryKeys.themes,
    queryFn: ({ signal }) => api.listThemes(signal),
  });

  const save = useMutation({
    mutationFn: ({ theme, patch }: { theme: Theme; patch: ThemeUpdate }) =>
      api.updateTheme(theme.id, patch),
    onSuccess: (theme) => {
      setSaved(WEEKDAY_NAMES[theme.day_of_week] ?? "Theme");
      void queryClient.invalidateQueries({ queryKey: queryKeys.themes });
      setTimeout(() => setSaved(null), 2500);
    },
  });

  if (themes.error) return <QueryError error={themes.error} what="themes" />;
  if (themes.isPending) return <Skeleton className="h-72 w-full" />;

  return (
    <div className="grid gap-4">
      <Alert tone="info">
        These are the store&apos;s themed days. The decision engine reads whatever is saved here —
        nothing is hard-coded, so edit them freely.
      </Alert>

      {saved ? <Alert tone="info">{saved} saved.</Alert> : null}
      {save.error ? <QueryError error={save.error} what="the theme change" /> : null}

      <TableWrap>
        <Table>
          <Thead>
            <tr>
              <Th className="w-28">Day</Th>
              <Th>Theme label</Th>
              <Th className="w-40">Focus category</Th>
              <Th className="w-40">Default post</Th>
              <Th className="w-44">Engagement</Th>
              <Th className="w-20" />
            </tr>
          </Thead>
          <Tbody>
            {themes.data.map((theme) => (
              <ThemeRow
                key={theme.id}
                theme={theme}
                busy={save.isPending}
                onSave={(patch) => save.mutate({ theme, patch })}
              />
            ))}
          </Tbody>
        </Table>
      </TableWrap>
    </div>
  );
}

function ThemeRow({
  theme,
  busy,
  onSave,
}: {
  theme: Theme;
  busy: boolean;
  onSave: (patch: ThemeUpdate) => void;
}) {
  const [label, setLabel] = useState(theme.label);
  const [focus, setFocus] = useState(theme.focus_category ?? "");
  const [postType, setPostType] = useState(theme.default_post_type ?? "");
  const [engagement, setEngagement] = useState(theme.default_engagement_type ?? "");

  const dirty =
    label !== theme.label ||
    focus !== (theme.focus_category ?? "") ||
    postType !== (theme.default_post_type ?? "") ||
    engagement !== (theme.default_engagement_type ?? "");

  return (
    <tr>
      <Td className="font-medium text-ink">{WEEKDAY_NAMES[theme.day_of_week]}</Td>
      <Td>
        <Input value={label} onChange={(event) => setLabel(event.target.value)} />
      </Td>
      <Td>
        <Select value={focus} onChange={(event) => setFocus(event.target.value)}>
          <option value="">Any</option>
          {CATEGORIES.map((value) => (
            <option key={value} value={value}>
              {value.replaceAll("_", " ")}
            </option>
          ))}
        </Select>
      </Td>
      <Td>
        <Select value={postType} onChange={(event) => setPostType(event.target.value)}>
          <option value="">Any</option>
          {POST_TYPES.map((value) => (
            <option key={value} value={value}>
              {value.replace("_", " ")}
            </option>
          ))}
        </Select>
      </Td>
      <Td>
        <Select value={engagement} onChange={(event) => setEngagement(event.target.value)}>
          <option value="">Any</option>
          {ENGAGEMENT_TYPES.map((value) => (
            <option key={value} value={value}>
              {value.replace("_", " ")}
            </option>
          ))}
        </Select>
      </Td>
      <Td>
        <Button
          size="sm"
          variant={dirty ? "primary" : "secondary"}
          disabled={!dirty || busy}
          onClick={() =>
            onSave({
              label,
              // The selects hold plain strings; an empty choice means "no preference", not "".
              focus_category: focus ? (focus as ProductCategory) : null,
              default_post_type: postType ? (postType as PostType) : null,
              default_engagement_type: engagement ? (engagement as EngagementType) : null,
            })
          }
        >
          Save
        </Button>
      </Td>
    </tr>
  );
}
