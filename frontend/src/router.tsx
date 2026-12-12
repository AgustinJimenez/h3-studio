import { createRootRoute, createRoute, createRouter, Outlet } from "@tanstack/react-router";
import TopNav from "./components/TopNav";
import SideRail from "./components/SideRail";
import QueueIndicator from "./components/QueueIndicator";
import VideosList from "./pages/VideosList";
import VideoDetail from "./pages/VideoDetail";
import CharactersList from "./pages/CharactersList";
import CharacterDetail from "./pages/CharacterDetail";
import PromptTagsList from "./pages/PromptTagsList";
import AnimateJobs from "./pages/AnimateJobs";
import SwapsList from "./pages/SwapsList";
import SwapDetail from "./pages/SwapDetail";
import RemakesList from "./pages/RemakesList";
import RemakeDetail from "./pages/RemakeDetail";
import ImageStudio from "./pages/ImageStudio";
import Assets from "./pages/Assets";
import Gallery from "./pages/Gallery";
import Loras from "./pages/Loras";

const rootRoute = createRootRoute({
  component: () => (
    <>
      <TopNav />
      <div className="flex">
        <SideRail />
        <div className="min-w-0 flex-1">
          <Outlet />
        </div>
      </div>
      <QueueIndicator />
    </>
  ),
});

const videosListRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/",
  component: VideosList,
});

const videoDetailRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/videos/$id",
  component: VideoDetail,
});

const charactersListRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/videos/$id/characters",
  component: CharactersList,
});

const characterDetailRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/videos/$id/characters/$characterId",
  component: CharacterDetail,
});

const promptTagsListRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/prompt-tags",
  component: PromptTagsList,
});

const animateJobsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/animate-jobs",
  component: AnimateJobs,
});

const swapsListRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/swaps",
  component: SwapsList,
});

const swapDetailRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/swaps/$id",
  component: SwapDetail,
});

const remakesListRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/remakes",
  component: RemakesList,
});

const remakeDetailRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/remakes/$id",
  component: RemakeDetail,
});

const imageStudioRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/image-studio",
  validateSearch: (search: Record<string, unknown>): { video?: string } =>
    typeof search.video === "string" && search.video ? { video: search.video } : {},
  component: ImageStudio,
});

const assetsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/assets",
  component: Assets,
});

const galleryRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/gallery",
  component: Gallery,
});

const lorasRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/loras",
  component: Loras,
});

const routeTree = rootRoute.addChildren([
  lorasRoute,
  galleryRoute,
  imageStudioRoute,
  assetsRoute,
  videosListRoute,
  videoDetailRoute,
  charactersListRoute,
  characterDetailRoute,
  promptTagsListRoute,
  animateJobsRoute,
  swapsListRoute,
  swapDetailRoute,
  remakesListRoute,
  remakeDetailRoute,
]);

export const router = createRouter({ routeTree });

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}
