#include "forgestride.h"
#include <assert.h>
int main(void) {
    const uint8_t request[] = "repos\nabc\np q\nref\na/b";
    const uint8_t links[] = "<a>; rel=\"next\"";
    uint8_t output[64];
    assert(fs_route(request,sizeof(request)-1,3,output,64)==26);
    assert(fs_next(links,sizeof(links)-1,output,64)==1 && output[0]=='a');
    uint64_t pairs[]={1,4,0,5,1,8}, totals[2];
    assert(fs_totals(pairs,6,totals,2)==1 && totals[0]==5 && totals[1]==12);
    return 0;
}
