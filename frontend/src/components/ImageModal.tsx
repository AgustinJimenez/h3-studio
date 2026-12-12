import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";

// Full-size view of one image; optional action button under it.
export default function ImageModal({
  src,
  title,
  onClose,
  actionLabel,
  onAction,
}: {
  src: string | null;
  title: string;
  onClose: () => void;
  actionLabel?: string;
  onAction?: () => void;
}) {
  return (
    <Dialog.Root open={src !== null} onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/80" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 flex max-h-[96vh] w-[96vw] max-w-[96vw] -translate-x-1/2 -translate-y-1/2 flex-col items-center gap-2 outline-none">
          <Dialog.Title className="text-sm font-semibold text-white">{title}</Dialog.Title>
          <Dialog.Description className="sr-only">Full size view</Dialog.Description>
          {src && <img src={src} alt={title} className="max-h-[84vh] max-w-full rounded object-contain" />}
          <div className="flex gap-2">
            {actionLabel && onAction && (
              <button type="button" className="btn-primary" onClick={() => { onAction(); onClose(); }}>
                {actionLabel}
              </button>
            )}
            <Dialog.Close asChild>
              <button type="button" className="flex items-center gap-1">
                <X size={14} /> Close
              </button>
            </Dialog.Close>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
