import { HashRouter, Route, Routes } from 'react-router-dom';
import { ToastProvider } from '@/lib/toast';
import { AppShell } from '@/components/AppShell';
import { Overview } from '@/pages/Overview';
import { Projects } from '@/pages/Projects';
import { ProjectDetail } from '@/pages/ProjectDetail';
import { TestRuns } from '@/pages/TestRuns';
import { RunDetail } from '@/pages/RunDetail';
import { Findings } from '@/pages/Findings';
import { Reports } from '@/pages/Reports';
import { Settings } from '@/pages/Settings';
import { NotFound } from '@/pages/NotFound';

/**
 * HashRouter: the FastAPI backend serves exactly one index.html at `/`,
 * so deep links must not depend on server-side routing support.
 */
export default function App() {
  return (
    <ToastProvider>
      <HashRouter>
        <Routes>
          <Route element={<AppShell />}>
            <Route path="/" element={<Overview />} />
            <Route path="/projects" element={<Projects />} />
            <Route path="/projects/:projectId" element={<ProjectDetail />} />
            <Route path="/runs" element={<TestRuns />} />
            <Route path="/runs/:runId" element={<RunDetail />} />
            <Route path="/findings" element={<Findings />} />
            <Route path="/reports" element={<Reports />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="*" element={<NotFound />} />
          </Route>
        </Routes>
      </HashRouter>
    </ToastProvider>
  );
}
