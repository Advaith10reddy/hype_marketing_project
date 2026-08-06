"use client";

import { queryKeys } from "@pourcast/api-client";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Skeleton,
} from "@pourcast/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

const WINDOW_DAYS = 90;

function isoDate(offsetDays = 0): string {
  const date = new Date();
  date.setDate(date.getDate() + offsetDays);
  return date.toISOString().slice(0, 10);
}

export function CalendarView() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);

  const window = { start: isoDate(), end: isoDate(WINDOW_DAYS) };

  const holidays = useQuery({
    queryKey: queryKeys.holidays(window),
    queryFn: ({ signal }) => api.listHolidays(window, signal),
  });

  const events = useQuery({
    queryKey: queryKeys.events(window),
    queryFn: ({ signal }) =>
      api.listEvents(
        {
          start: new Date().toISOString(),
          end: new Date(Date.now() + WINDOW_DAYS * 864e5).toISOString(),
        },
        signal,
      ),
  });

  const refresh = useMutation({
    mutationFn: () => api.refreshEvents(),
    onSuccess: (result) => {
      setNotice(
        result.message ??
          `${result.provider}: ${result.fetched} fetched, ${result.created} new, ${result.updated} updated.`,
      );
      void queryClient.invalidateQueries({ queryKey: ["events"] });
    },
  });

  const seed = useMutation({
    mutationFn: () => api.seedHolidays(),
    onSuccess: () => {
      setNotice("Holiday calendar seeded.");
      void queryClient.invalidateQueries({ queryKey: ["holidays"] });
    },
  });

  return (
    <div className="grid gap-6">
      {notice ? <Alert tone="info">{notice}</Alert> : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Upcoming holidays</CardTitle>
            <CardDescription>
              Next {WINDOW_DAYS} days. Each one carries the categories it favours, which the
              decision engine uses to bias what gets promoted.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {holidays.error ? <QueryError error={holidays.error} what="holidays" /> : null}
            {holidays.isPending ? (
              <Skeleton className="h-40 w-full" />
            ) : holidays.data && holidays.data.length > 0 ? (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {holidays.data.map((holiday) => {
                  const categories = (holiday.relevance?.categories ?? []) as string[];
                  const boost = holiday.relevance?.boost as number | undefined;
                  return (
                    <li key={holiday.id} className="flex flex-wrap items-baseline gap-2 py-2.5">
                      <span className="w-24 shrink-0 font-mono text-xs text-slate-500">
                        {holiday.observed_on}
                      </span>
                      <span className="font-medium text-slate-900 dark:text-slate-100">
                        {holiday.name}
                      </span>
                      {categories.map((category) => (
                        <Badge key={category} tone="info">
                          {category}
                        </Badge>
                      ))}
                      {boost && boost > 1 ? (
                        <span className="text-xs text-slate-500">×{boost}</span>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <EmptyState
                title="No holidays in this window"
                hint={
                  <Button size="sm" onClick={() => seed.mutate()} disabled={seed.isPending}>
                    Seed the calendar
                  </Button>
                }
              />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Local events</CardTitle>
            <CardDescription>
              Near the store, refreshed daily. A big night nearby is a real reason to feature beer
              or whiskey that week.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="mb-3">
              <Button size="sm" onClick={() => refresh.mutate()} disabled={refresh.isPending}>
                {refresh.isPending ? "Refreshing…" : "Refresh now"}
              </Button>
            </div>
            {events.error ? <QueryError error={events.error} what="local events" /> : null}
            {refresh.error ? <QueryError error={refresh.error} what="the events refresh" /> : null}
            {events.isPending ? (
              <Skeleton className="h-40 w-full" />
            ) : events.data && events.data.length > 0 ? (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {events.data.map((event) => (
                  <li key={event.id} className="py-2.5">
                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className="w-24 shrink-0 font-mono text-xs text-slate-500">
                        {new Date(event.starts_at).toLocaleDateString()}
                      </span>
                      <span className="font-medium text-slate-900 dark:text-slate-100">
                        {event.title}
                      </span>
                      {event.category ? <Badge>{event.category}</Badge> : null}
                    </div>
                    <div className="mt-0.5 pl-24 text-xs text-slate-500">
                      {event.venue}
                      {event.distance_km ? ` · ${Number(event.distance_km).toFixed(1)} km` : ""}
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState
                title="No local events"
                hint="Set EVENTS_PROVIDER and a provider API key to pull them in, then refresh."
              />
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
