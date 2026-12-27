#include "forgestride.h"
#include <assert.h>
int main(void) {
    const uint8_t request[] = "repos\nabc\np q\nref\na/b";
    const uint8_t links[] = "<a>; rel=\"next\"";
    uint8_t output[64];
    assert(fs_route(request,sizeof(request)-1,3,output,64)==26);
    assert(fs_next(links,sizeof(links)-1,output,64)==1 && output[0]=='a');
    return 0;
}
