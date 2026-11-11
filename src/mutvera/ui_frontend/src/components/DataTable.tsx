import { useMemo, useState, type KeyboardEvent, type ReactNode } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';

export type Column<Row> = {
  key: string;
  header: string;
  /** Access API for sorting; defaults to row[key]. */
  sortValue?: (row: Row) => string | number | null;
  align?: 'left' | 'right';
  width?: string;
  render: (row: Row) => ReactNode;
};

type DataTableProps<Row> = {
  columns: Column<Row>[];
  rows: Row[];
  rowId: (row: Row) => string;
  onRowClick?: (row: Row) => void;
  selectedId?: string | null;
  caption?: string;
  /** Fixed layout: columns honor explicit widths, table never exceeds its card. */
  fixed?: boolean;
};

/**
 * Dense data table with client-side sorting.
 * Numeric columns: right-aligned, tabular nums. Row selection: aria-selected + click/Enter.
 */
export function DataTable<Row>({
  columns,
  rows,
  rowId,
  onRowClick,
  selectedId,
  caption,
  fixed = false,
}: DataTableProps<Row>) {
  const [sort, setSort] = useState<{ key: string; dir: 'asc' | 'desc' } | null>(null);

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const col = columns.find((c) => c.key === sort.key);
    if (!col) return rows;
    const get = col.sortValue ?? ((row: Row) => (row as Record<string, unknown>)[col.key] as string | number | null);
    const dir = sort.dir === 'asc' ? 1 : -1;
    return [...rows].sort((a, b) => {
      const av = get(a);
      const bv = get(b);
      if (av == null && bv == null) return 0;
      if (av == null) return 1;
      if (bv == null) return -1;
      if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * dir;
      return String(av).localeCompare(String(bv)) * dir;
    });
  }, [rows, sort, columns]);

  const toggleSort = (key: string) => {
    setSort((prev) => {
      if (prev?.key !== key) return { key, dir: 'asc' };
      if (prev.dir === 'asc') return { key, dir: 'desc' };
      return null;
    });
  };

  const onRowKey = (row: Row) => (event: KeyboardEvent<HTMLTableRowElement>) => {
    if (!onRowClick) return;
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      onRowClick(row);
    }
  };

  return (
    <div className="table-wrap">
      <table className={`data${fixed ? ' fixed' : ''}`}>
        {caption ? <caption className="faint small" style={{ textAlign: 'left', captionSide: 'top', padding: '0 0 6px' }}>{caption}</caption> : null}
        <thead>
          <tr>
            {columns.map((col) => {
              const sortable = Boolean(col.sortValue);
              const active = sort?.key === col.key;
              return (
                <th
                  key={col.key}
                  scope="col"
                  style={col.width ? { width: col.width } : undefined}
                  className={[col.align === 'right' ? 'num' : '', sortable ? 'sortable' : ''].filter(Boolean).join(' ')}
                  aria-sort={active ? (sort.dir === 'asc' ? 'ascending' : 'descending') : undefined}
                  onClick={sortable ? () => toggleSort(col.key) : undefined}
                >
                  <span className="th-inner">
                    {col.header}
                    {sortable ? (
                      active ? (
                        sort.dir === 'asc' ? <ChevronRight size={11} style={{ transform: 'rotate(-90deg)' }} /> : <ChevronDown size={11} />
                      ) : (
                        <ChevronDown size={11} style={{ opacity: 0.35 }} />
                      )
                    ) : null}
                  </span>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {sorted.map((row) => {
            const id = rowId(row);
            const selected = selectedId != null && selectedId === id;
            return (
              <tr
                key={id}
                className={[onRowClick ? 'clickable' : '', selected ? 'selected' : ''].filter(Boolean).join(' ')}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
                onKeyDown={onRowKey(row)}
                tabIndex={onRowClick ? 0 : undefined}
                aria-selected={onRowClick ? selected : undefined}
              >
                {columns.map((col) => (
                  <td key={col.key} className={col.align === 'right' ? 'num' : undefined}>
                    {col.render(row)}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
