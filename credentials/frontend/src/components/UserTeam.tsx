import { useState, useEffect } from 'react';
import { downloadConfig, fetchUserTeam, UserTeam } from '../scripts/net';
import { ActionIcon, Alert, Box, Button, CopyButton, Table, Text, Tooltip } from '@mantine/core';
import { FaRegCopy } from "react-icons/fa";
import { FaCheck } from "react-icons/fa6";
import { useApi } from '../scripts/utils';
import { Panel } from './Panel';

export const UserTeamPage = () => {
    const { token, error, setError, onError } = useApi();
    const [team, setTeam] = useState<UserTeam | null>(null);
    const [downloaded, setDownloaded] = useState(false);

    useEffect(() => {
        fetchUserTeam(token).then(setTeam).catch(onError);
    }, [token, onError]);

    if (!team) {
        return <Panel title="Team Info" error={error}>{!error && "Loading..."}</Panel>;
    }

    const handleDownload = () => {
        setError('');
        setDownloaded(false);
        downloadConfig(token, `team${team.id}-${team.profile}.conf`)
            .then(() => setDownloaded(true))
            .catch(onError);
    };

    return <Panel title={`Team Info - ${team.team_name}`} error={error}>
        <Table my={15} data={{
            head: ['Team ID', 'Profile No.', 'Server IP'],
            body: [[team.id, team.profile, `10.60.${team.id}.1`]],
        }} />
        <Box my={15} display="flex">
            <Text><strong>Token: </strong>{team.token}</Text>
            <CopyButton value={team.token} timeout={2000}>
                {({ copied, copy }) => (
                    <Tooltip label={copied ? 'Copied' : 'Copy'} withArrow position="right">
                        <ActionIcon color={copied ? 'teal' : 'gray'} variant="subtle" aria-label="Copy the token" onClick={copy}>
                            {copied ? <FaCheck /> : <FaRegCopy />}
                        </ActionIcon>
                    </Tooltip>
                )}
            </CopyButton>
        </Box>
        <Text size="sm" c="dimmed">
            It is also the root password of your VM, unless the organizers changed the token during the game:
            in that case the VM keeps the old one until it is reset.
        </Text>
        <Button mt="md" onClick={handleDownload}>Download Configuration</Button>
        {downloaded && <Alert color='teal' mt="md">Configuration downloaded</Alert>}
    </Panel>
}
