import { ActionIcon, Alert, Box, Container, Paper, Space, Title } from '@mantine/core';
import { ReactNode } from 'react';
import { IoLogOut } from 'react-icons/io5';
import { useSession } from '../scripts/utils';

/** The box every page is made of: a title, the content and the last error. */
export const Panel = ({ title, error, children }: { title: string, error?: string, children?: ReactNode }) => {
    const [session, setSession] = useSession();

    return <Container size="sm" className='center-flex' style={{ flex: 1 }}>
        <Paper bg="dark" p={30} radius={10} style={{ flex: 1 }}>
            <Box className='center-flex'>
                <Title order={1}>{title}</Title>
                <Box style={{ flex: 1 }} />
                {session && <ActionIcon color='red' variant='light' size="lg" aria-label="Log out" onClick={() => setSession(null)}>
                    <IoLogOut size={20} />
                </ActionIcon>}
            </Box>
            <Space h="md" />
            {children}
            {error && <Alert color='red' mt="md">{error}</Alert>}
        </Paper>
    </Container>
}
