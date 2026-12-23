from abc import ABC, abstractmethod
from typing import Any, Callable, Optional

DownloadProgressCallback = Callable[[dict[str, Any]], None]

class BaseDownloader(ABC):
    @abstractmethod
    def can_handle(self, url: str) -> bool:
        """Returns True if this downloader can handle the given URL."""
        pass
        
    @abstractmethod
    def download(
        self,
        url: str,
        output_dir: str,
        progress_callback: Optional[DownloadProgressCallback] = None,
        max_height: Optional[int] = None,
        name_suffix: str = "",
    ) -> Optional[str]:
        """Downloads the media and returns the path to the downloaded file.

        max_height picks the best quality up to that resolution, or the closest
        one above it when nothing smaller exists. name_suffix keeps different
        variants of the same media in separate files.
        """
        pass

class BaseProcessor(ABC):
    @abstractmethod
    def process(self, file_path: str) -> str:
        """Processes (analyzes, repairs, optimizes) the media and returns the new path."""
        pass
