import { Link } from 'react-router-dom';
import { FileQuestion } from 'lucide-react';
import { useI18n } from '@/lib/i18n';
import { EmptyState } from '@/components/States';
import { Button } from '@/components/Button';

export function NotFound() {
  const { t } = useI18n();
  return (
    <EmptyState
      icon={<FileQuestion size={28} strokeWidth={1.5} />}
      title={t('notFound.title')}
      desc={t('notFound.desc')}
      action={
        <Link to="/">
          <Button variant="secondary">{t('notFound.action')}</Button>
        </Link>
      }
    />
  );
}
