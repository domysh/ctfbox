import {
    Alert,
    Button,
    Card,
    Code,
    Group,
    NumberInput,
    NumberInputProps,
    SimpleGrid,
    Stack,
    Text,
    TextInput,
    Title,
} from "@mantine/core";
import { useState } from "react";
import {
    AdminSettings,
    adminSend,
    fromLocalInput,
    toLocalInput,
    useAdminMutation,
} from "../../scripts/admin";

type NumberKey =
    | "tick_time"
    | "flag_expire_ticks"
    | "initial_service_score"
    | "max_flags_per_request"
    | "submission_timeout"
    | "grace_time"
    | "checker_timeout";

const NUMBERS: ({ key: NumberKey } & NumberInputProps)[] = [
    {
        key: "tick_time",
        label: "Tick time (s)",
        description: "Length of one round, applied from the next one",
        min: 5,
    },
    {
        key: "flag_expire_ticks",
        label: "Flag expiration (ticks)",
        description: "How many rounds a flag stays worth points",
        min: 1,
    },
    {
        key: "initial_service_score",
        label: "Initial service score",
        description: "Only affects services added from now on",
        min: 1,
        allowDecimal: true,
    },
    {
        key: "max_flags_per_request",
        label: "Max flags per request",
        description: "Extra flags in a submission are ignored",
        min: 1,
    },
    {
        key: "submission_timeout",
        label: "Submission rate limit (s)",
        description: "0 disables the limit",
        min: 0,
        step: 0.01,
        decimalScale: 3,
        allowDecimal: true,
    },
    {
        key: "grace_time",
        label: "Grace time (s)",
        description: "Network locked before the start",
        min: 0,
    },
    {
        key: "checker_timeout",
        label: "Checker timeout (s)",
        description: "How long a single check may take",
        min: 5,
    },
];

export const SettingsPanel = ({ settings }: { settings: AdminSettings }) => {
    // Only what was typed here: everything else keeps following the server, and
    // is never sent back over a change somebody else just made.
    const [draft, setDraft] = useState<Partial<Record<NumberKey, number | string>>>({});
    const [endTime, setEndTime] = useState<string | null>(null);

    const current = (key: NumberKey) => settings[key] ?? 0;

    const changes: Record<string, unknown> = {};
    for (const { key } of NUMBERS) {
        const value = draft[key] ?? "";
        if (value === "" || Number(value) === current(key)) continue;
        if (key === "submission_timeout" && Number(value) === 0)
            changes.clear_submission_timeout = true;
        else changes[key] = Number(value);
    }
    if (endTime !== null && endTime !== toLocalInput(settings.end_time)) {
        if (endTime) changes.end_time = fromLocalInput(endTime);
        else changes.clear_end_time = true;
    }

    const save = useAdminMutation(async () => {
        await adminSend("/settings", "PATCH", changes);
        setDraft({});
        setEndTime(null);
    });

    return (
        <Stack gap="lg">
            <Alert color="blue" title="Where these settings live">
                Changes take effect immediately and are written back to
                config.json, so a restart keeps them. The tick length changes the
                round boundaries from the next round on.
            </Alert>

            <Card withBorder padding="md">
                <Title order={4}>Game settings</Title>
                <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }} mt="md">
                    {NUMBERS.map(({ key, ...props }) => (
                        <NumberInput
                            key={key}
                            allowDecimal={false}
                            {...props}
                            value={draft[key] ?? current(key)}
                            onChange={(value) => setDraft({ ...draft, [key]: value })}
                        />
                    ))}
                    <TextInput
                        type="datetime-local"
                        label="End time"
                        description="Empty means the game never ends on its own"
                        value={endTime ?? toLocalInput(settings.end_time)}
                        onChange={(event) => setEndTime(event.currentTarget.value)}
                    />
                </SimpleGrid>
                <Group mt="md">
                    <Button
                        loading={save.isPending}
                        disabled={Object.keys(changes).length === 0}
                        onClick={() => save.mutate()}
                    >
                        Save settings
                    </Button>
                    {save.isSuccess && Object.keys(changes).length === 0 && (
                        <Text c="green" size="sm">
                            Saved
                        </Text>
                    )}
                </Group>
            </Card>

            <Card withBorder padding="md">
                <Title order={4}>Read only</Title>
                <Text size="sm" c="dimmed">
                    Start time: {settings.start_time ?? "-"} · flag format:{" "}
                    <Code>{settings.flag_regex}</Code>
                </Text>
                <Text size="sm" c="dimmed">
                    Teams, services, VM sizing and the WireGuard topology are
                    part of the infrastructure: change them in config.json and
                    redeploy with <Code>./run.py deploy</Code>.
                </Text>
            </Card>
        </Stack>
    );
};
