import { useState } from 'react';
import { API } from '../api/client';
import { Icon } from './Icon';

type Size = 'sm' | 'md' | 'lg';
const GLYPH: Record<Size, number> = { sm: 16, md: 22, lg: 40 };

/**
 * A file's plate preview in a fixed-size box, so a row is the same height with or without
 * an image. Files without a preview (or whose image fails to load) show a neutral glyph.
 */
export function Thumb({
  fileId,
  available,
  alt,
  size = 'sm',
}: {
  fileId: number | null | undefined;
  /** Whether the server says this file has a preview. */
  available: boolean | null | undefined;
  alt: string;
  size?: Size;
}) {
  const [failedFor, setFailedFor] = useState<number | null>(null);
  const show = !!available && fileId != null && failedFor !== fileId;
  return (
    <span className="thumb" data-size={size} data-empty={show ? undefined : true} title={show ? undefined : 'No plate preview'}>
      {show ? (
        <img
          src={`${API}/files/${fileId}/thumbnail`}
          alt={alt}
          loading="lazy"
          decoding="async"
          onError={() => setFailedFor(fileId)}
        />
      ) : (
        <Icon name="cube" size={GLYPH[size]} />
      )}
    </span>
  );
}
