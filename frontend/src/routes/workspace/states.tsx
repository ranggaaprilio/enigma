export function LoadingState({ message }: { message: string }) {
  return (
    <div className="rounded-md border border-dashed border-line bg-white p-6 text-ink/72">
      {message}
    </div>
  );
}

export function ErrorState({ message }: { message: string }) {
  return (
    <div className="rounded-md border border-danger/30 bg-[#fff5f2] p-6 text-danger">
      {message}
    </div>
  );
}
