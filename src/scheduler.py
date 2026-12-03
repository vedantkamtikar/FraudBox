import argparse
import logging
import time
from typing import Optional, List, Dict, Any
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from src.registry import list_sources
from src.pipeline.runner import run_source_pipeline

logger = logging.getLogger(__name__)


def parse_frequency_hours(frequency: str) -> int:
    """Parse frequency strings like '12h', '24h', '6h' into integer hours."""
    clean = (frequency or "24h").lower().replace("h", "").strip()
    try:
        return max(1, int(clean))
    except Exception:
        return 24


class FraudBoxScheduler:
    """External scheduler triggering the full LangGraph pipeline based on source frequencies."""

    def __init__(self):
        self.scheduler = BackgroundScheduler()

    def schedule_source_jobs(self, tier: Optional[str] = None):
        """Register active sources into the background scheduler."""
        sources = list_sources(enabled_only=True)
        if tier:
            sources = [s for s in sources if (s.get("tier") or "").upper() == tier.upper()]

        logger.info(f"Configuring scheduler for {len(sources)} active sources...")
        for s in sources:
            source_id = str(s["source_id"])
            freq_hours = parse_frequency_hours(s.get("frequency", "24h"))
            job_id = f"job_source_{source_id}"

            self.scheduler.add_job(
                func=run_source_pipeline,
                args=[source_id],
                trigger=IntervalTrigger(hours=freq_hours),
                id=job_id,
                name=f"Collection: {s['name']}",
                replace_existing=True,
            )
            logger.info(f"Scheduled source '{s['name']}' every {freq_hours}h")

    def run_once(self, tier: Optional[str] = None, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Execute a single synchronous sweep across enabled sources."""
        sources = list_sources(enabled_only=True)
        if tier:
            sources = [s for s in sources if (s.get("tier") or "").upper() == tier.upper()]
        if limit is not None:
            sources = sources[:limit]

        results = []
        for s in sources:
            source_id = str(s["source_id"])
            logger.info(f"Running pipeline sweep for '{s['name']}' ({s.get('collection_method')}, Tier {s.get('tier')})")
            try:
                state = run_source_pipeline(source_id)
                results.append({"source_id": source_id, "name": s["name"], "stats": state.get("stats", {}), "errors": state.get("errors", [])})
            except Exception as e:
                logger.error(f"Sweep failed for source '{s['name']}': {e}")
                results.append({"source_id": source_id, "name": s["name"], "stats": {}, "errors": [str(e)]})
        return results

    def start(self, tier: Optional[str] = None):
        """Start the background scheduler."""
        if not self.scheduler.running:
            self.schedule_source_jobs(tier=tier)
            self.scheduler.start()
            logger.info("FraudBoxScheduler background scheduler started.")

    def shutdown(self):
        """Gracefully stop the scheduler."""
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
            logger.info("FraudBoxScheduler stopped.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="FraudBox automated collection scheduler")
    parser.add_argument("--run-once", action="store_true", help="Run one collection sweep and exit")
    parser.add_argument("--tier", type=str, default=None, help="Filter sources by tier (S, A, B, C)")
    parser.add_argument("--limit", type=int, default=None, help="Max sources to run in --run-once mode")
    args = parser.parse_args()

    sched = FraudBoxScheduler()
    if args.run_once:
        summary = sched.run_once(tier=args.tier, limit=args.limit)
        print(f"Completed sweep for {len(summary)} source(s).")
    else:
        sched.start(tier=args.tier)
        print("FraudBoxScheduler running. Press Ctrl+C to exit.")
        try:
            while True:
                time.sleep(5)
        except KeyboardInterrupt:
            sched.shutdown()
