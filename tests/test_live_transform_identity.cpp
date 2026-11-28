#include "../game/server/live_transform_identity.h"
#include <cassert>

int main()
{
    LiveTransformIdentity identities;
    constexpr unsigned sourceId = 7;
    // Both handles match the requested class, name and old position.
    int actor, duplicate;
    LiveTransformMatch<int*> matches;
    matches.Observe(&actor);
    matches.Observe(&duplicate);
    assert(!matches.Unique());
    identities.Reject(sourceId);

    // A later edit could uniquely match the other object at a new position.
    LiveTransformMatch<int*> retry;
    retry.Observe(&duplicate);
    assert(retry.Unique() == &duplicate);
    assert(!identities.Enabled(sourceId));
    assert(identities.Enabled(sourceId + 1));
    identities.Reset();
    assert(identities.Enabled(sourceId));
}
